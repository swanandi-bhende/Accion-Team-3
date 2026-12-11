"""Tests for in-place simulated marketplace bid amendments."""

import asyncio
import unittest
from decimal import Decimal

from bidding.models import (
    BidAmendmentReason,
    BidAmendmentRequest,
    BidAmendmentStatus,
)
from bidding.simulated_marketplace import SimulatedMarketplaceAdapter
from bidding.engine import BiddingEngine
from bidding.models import BidPolicyConfig, BidRequest, BidSubmissionStatus
from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask


async def _accepted(adapter, *, agent_id="agent-1", task_id="task-1"):
    engine = BiddingEngine(
        BidPolicyConfig(max_pending_bids_per_agent=2),
        adapter,
        clock=lambda: 100,
    )
    request = BidRequest(
        agent_id=agent_id,
        task=MarketplaceTask(
            task_id=task_id,
            bounty_amount=100.0,
            status="open",
        ),
        decision=DecisionResult(task_id=task_id, suitable=True),
    )
    result = await engine.submit_bid(request)
    assert result.status == BidSubmissionStatus.SUBMITTED
    return engine, result.receipt


def _amendment(
    receipt,
    *,
    counter_offer_id="offer-1",
    amount="90",
    expected_amount="80.00",
    expected_revision=0,
    agent_id=None,
    task_id=None,
    submission_id=None,
    currency="SIM",
):
    return BidAmendmentRequest(
        agent_id=agent_id or receipt.agent_id,
        task_id=task_id or receipt.task_id,
        submission_id=submission_id or receipt.submission_id,
        counter_offer_id=counter_offer_id,
        expected_previous_amount=Decimal(expected_amount),
        expected_revision=expected_revision,
        proposed_amount=Decimal(amount),
        currency=currency,
    )


class SimulatedMarketplaceAmendmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_successful_amendment_preserves_submission_and_updates_amount(self):
        adapter = SimulatedMarketplaceAdapter()
        engine, receipt = await _accepted(adapter)

        result = await adapter.amend_bid(_amendment(receipt))

        self.assertEqual(result.status, BidAmendmentStatus.AMENDED)
        self.assertEqual(result.receipt.previous_amount, Decimal("80.00"))
        self.assertEqual(result.receipt.updated_amount, Decimal("90"))
        self.assertEqual(result.receipt.environment, "simulation")
        self.assertEqual(result.receipt.submission_id, receipt.submission_id)
        self.assertEqual(
            adapter.active_bid_amount(
                receipt.agent_id,
                receipt.task_id,
                receipt.submission_id,
            ),
            Decimal("90"),
        )
        self.assertEqual(engine.pending_bids("agent-1"), (receipt,))
        self.assertEqual(engine.pending_count("agent-1"), 1)

    async def test_invalid_submission_identity_is_rejected(self):
        adapter = SimulatedMarketplaceAdapter()
        _, receipt = await _accepted(adapter)

        result = await adapter.amend_bid(
            _amendment(receipt, submission_id="stale-submission")
        )

        self.assertEqual(result.status, BidAmendmentStatus.REJECTED)
        self.assertEqual(
            result.issue.reason,
            BidAmendmentReason.SUBMISSION_ID_MISMATCH,
        )

    async def test_currency_mismatch_is_rejected(self):
        adapter = SimulatedMarketplaceAdapter()
        _, receipt = await _accepted(adapter)

        result = await adapter.amend_bid(_amendment(receipt, currency="USD"))

        self.assertEqual(result.status, BidAmendmentStatus.REJECTED)
        self.assertEqual(
            result.issue.reason,
            BidAmendmentReason.CURRENCY_MISMATCH,
        )

    async def test_amount_above_bounty_is_rejected(self):
        adapter = SimulatedMarketplaceAdapter()
        _, receipt = await _accepted(adapter)

        result = await adapter.amend_bid(
            _amendment(receipt, amount="100.01")
        )

        self.assertEqual(result.status, BidAmendmentStatus.REJECTED)
        self.assertEqual(
            result.issue.reason,
            BidAmendmentReason.AMOUNT_EXCEEDS_BOUNTY,
        )

    async def test_duplicate_amendment_returns_original_receipt(self):
        adapter = SimulatedMarketplaceAdapter()
        _, receipt = await _accepted(adapter)
        request = _amendment(receipt)

        first = await adapter.amend_bid(request)
        replay = await adapter.amend_bid(request)

        self.assertEqual(first.status, BidAmendmentStatus.AMENDED)
        self.assertEqual(replay.status, BidAmendmentStatus.ALREADY_APPLIED)
        self.assertEqual(replay.receipt, first.receipt)
        self.assertEqual(replay.receipt.revision, 1)

    async def test_reused_id_with_different_terms_is_rejected(self):
        adapter = SimulatedMarketplaceAdapter()
        _, receipt = await _accepted(adapter)
        await adapter.amend_bid(_amendment(receipt))

        conflict = await adapter.amend_bid(
            _amendment(receipt, amount="91")
        )

        self.assertEqual(conflict.status, BidAmendmentStatus.REJECTED)
        self.assertEqual(
            conflict.issue.reason,
            BidAmendmentReason.AMENDMENT_ID_REUSED,
        )
        self.assertEqual(
            adapter.active_bid_amount(
                receipt.agent_id,
                receipt.task_id,
                receipt.submission_id,
            ),
            Decimal("90"),
        )

    async def test_concurrent_amendments_cannot_overwrite_same_revision(self):
        adapter = SimulatedMarketplaceAdapter()
        _, receipt = await _accepted(adapter)

        first, second = await asyncio.gather(
            adapter.amend_bid(
                _amendment(receipt, counter_offer_id="offer-a", amount="90")
            ),
            adapter.amend_bid(
                _amendment(receipt, counter_offer_id="offer-b", amount="92")
            ),
        )

        self.assertCountEqual(
            [first.status, second.status],
            [BidAmendmentStatus.AMENDED, BidAmendmentStatus.REJECTED],
        )
        rejected = (
            first
            if first.status == BidAmendmentStatus.REJECTED
            else second
        )
        self.assertEqual(
            rejected.issue.reason,
            BidAmendmentReason.STALE_REVISION,
        )
        self.assertEqual(
            adapter.active_bid_amount(
                receipt.agent_id,
                receipt.task_id,
                receipt.submission_id,
            ),
            Decimal("90") if first.status == BidAmendmentStatus.AMENDED else Decimal("92"),
        )

    async def test_stale_amendment_cannot_overwrite_a_newer_amendment(self):
        adapter = SimulatedMarketplaceAdapter()
        _, receipt = await _accepted(adapter)
        applied = await adapter.amend_bid(_amendment(receipt, amount="90"))

        stale = await adapter.amend_bid(
            _amendment(
                receipt,
                counter_offer_id="stale-offer",
                amount="85",
                expected_amount="90",
                expected_revision=0,
            )
        )

        self.assertEqual(applied.status, BidAmendmentStatus.AMENDED)
        self.assertEqual(stale.status, BidAmendmentStatus.REJECTED)
        self.assertEqual(stale.issue.reason, BidAmendmentReason.STALE_REVISION)
        self.assertEqual(
            adapter.active_bid_amount(
                receipt.agent_id,
                receipt.task_id,
                receipt.submission_id,
            ),
            Decimal("90"),
        )

    async def test_terminal_release_still_works_after_amendment(self):
        adapter = SimulatedMarketplaceAdapter()
        engine, receipt = await _accepted(adapter)
        amendment = await adapter.amend_bid(_amendment(receipt))

        released = await engine.release_pending_bid(
            receipt.agent_id,
            receipt.task_id,
            receipt.submission_id,
        )

        self.assertEqual(amendment.status, BidAmendmentStatus.AMENDED)
        self.assertTrue(released)
        self.assertEqual(engine.pending_count(receipt.agent_id), 0)
        self.assertIsNone(
            adapter.active_bid_amount(
                receipt.agent_id,
                receipt.task_id,
                receipt.submission_id,
            )
        )


if __name__ == "__main__":
    unittest.main()
