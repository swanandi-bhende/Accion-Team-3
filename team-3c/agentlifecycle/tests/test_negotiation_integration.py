"""Tests for negotiation decisions orchestrating simulated amendments."""

import asyncio
import time
import unittest
from decimal import Decimal

from bidding.engine import BiddingEngine
from bidding.models import (
    BidPolicyConfig,
    BidRequest,
    BidSubmissionStatus,
    CounterOffer,
    NegotiationPolicyConfig,
    NegotiationStatus,
    BidAmendmentStatus,
)
from bidding.negotiation import NegotiationEngine
from bidding.negotiation_service import NegotiationAmendmentService
from bidding.simulated_marketplace import SimulatedMarketplaceAdapter
from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask


class NegotiationAmendmentIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = int(time.time())
        self.adapter = SimulatedMarketplaceAdapter()
        self.bidding_engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=2),
            self.adapter,
            clock=lambda: self.now,
        )
        task = MarketplaceTask(
            task_id="task-1",
            bounty_amount=100.0,
            deadline=self.now + 3600,
            status="open",
        )
        submitted = await self.bidding_engine.submit_bid(
            BidRequest(
                agent_id="agent-1",
                task=task,
                decision=DecisionResult(task_id="task-1", suitable=True),
            )
        )
        self.assertEqual(submitted.status, BidSubmissionStatus.SUBMITTED)
        self.receipt = submitted.receipt
        self.negotiation = NegotiationEngine(
            NegotiationPolicyConfig(
                currency="SIM",
                min_acceptable_bid_ratio=Decimal("0.50"),
                max_acceptable_bid_ratio=Decimal("0.95"),
                max_negotiation_rounds=3,
                decimal_precision=2,
            ),
            clock=lambda: self.now,
        )
        self.service = NegotiationAmendmentService(
            self.negotiation,
            self.adapter,
            timeout_seconds=0.1,
        )
        self.service.register_submission(
            self.receipt,
            bounty_amount=Decimal("100"),
            current_bid_amount=Decimal("80.00"),
            currency="SIM",
            task_deadline=self.now + 3600,
        )

    def offer(
        self,
        offer_id="offer-1",
        *,
        amount="90",
        agent_id="agent-1",
        task_id="task-1",
        submission_id=None,
        currency="SIM",
        deadline=None,
    ):
        return CounterOffer(
            counter_offer_id=offer_id,
            agent_id=agent_id,
            task_id=task_id,
            submission_id=submission_id or self.receipt.submission_id,
            proposed_amount=Decimal(amount),
            currency=currency,
            negotiation_deadline=(
                self.now + 600 if deadline is None else deadline
            ),
        )

    async def test_successful_negotiation_amends_existing_submission(self):
        result = await self.service.process_counter_offer(self.offer())

        self.assertEqual(
            result.negotiation_decision.status,
            NegotiationStatus.ACCEPTED,
        )
        self.assertEqual(
            result.amendment_result.status,
            BidAmendmentStatus.AMENDED,
        )
        self.assertEqual(
            result.amendment_result.receipt.updated_amount,
            Decimal("90.00"),
        )
        self.assertEqual(
            result.amendment_result.receipt.submission_id,
            self.receipt.submission_id,
        )
        self.assertEqual(len(self.adapter.accepted_receipts), 1)
        self.assertEqual(self.bidding_engine.pending_count("agent-1"), 1)

    async def test_rejected_negotiation_does_not_amend_marketplace_bid(self):
        result = await self.service.process_counter_offer(
            self.offer(amount="49")
        )

        self.assertEqual(
            result.negotiation_decision.status,
            NegotiationStatus.REJECTED,
        )
        self.assertIsNone(result.amendment_result)
        self.assertEqual(
            self.adapter.active_bid_amount(
                "agent-1",
                "task-1",
                self.receipt.submission_id,
            ),
            Decimal("80.00"),
        )

    async def test_wrong_submission_identity_does_not_amend(self):
        result = await self.service.process_counter_offer(
            self.offer(submission_id="not-the-submission")
        )

        self.assertEqual(
            result.negotiation_decision.status,
            NegotiationStatus.INVALID,
        )
        self.assertIsNone(result.amendment_result)
        self.assertEqual(self.adapter.accepted_receipts, (self.receipt,))

    async def test_currency_mismatch_does_not_amend(self):
        result = await self.service.process_counter_offer(
            self.offer(currency="USD")
        )

        self.assertEqual(
            result.negotiation_decision.rejection_reason.value,
            "currency_mismatch",
        )
        self.assertIsNone(result.amendment_result)

    async def test_counter_offer_above_bounty_does_not_amend(self):
        result = await self.service.process_counter_offer(
            self.offer(amount="100.01")
        )

        self.assertEqual(
            result.negotiation_decision.rejection_reason.value,
            "amount_exceeds_bounty",
        )
        self.assertIsNone(result.amendment_result)

    async def test_duplicate_offer_is_confirmed_once_without_new_submission(self):
        first = await self.service.process_counter_offer(self.offer())
        replay = await self.service.process_counter_offer(self.offer())

        self.assertEqual(first, replay)
        self.assertEqual(
            replay.amendment_result.status,
            BidAmendmentStatus.AMENDED,
        )
        self.assertEqual(len(self.adapter.accepted_receipts), 1)
        self.assertEqual(self.bidding_engine.pending_count("agent-1"), 1)

    async def test_lost_amendment_response_is_recovered_by_lookup(self):
        self.adapter.amendment_response_failure_callback = (
            lambda _request: RuntimeError("response lost")
        )

        outcome = await self.service.process_counter_offer(self.offer())

        self.assertEqual(
            outcome.amendment_result.status,
            BidAmendmentStatus.ALREADY_APPLIED,
        )
        self.assertEqual(
            outcome.amendment_result.receipt.updated_amount,
            Decimal("90.00"),
        )
        self.assertEqual(len(self.adapter.accepted_receipts), 1)

    async def test_unknown_amendment_outcome_is_not_reported_as_success(self):
        self.adapter.amendment_response_failure_callback = (
            lambda _request: RuntimeError("response lost")
        )
        self.adapter.amendment_lookup_failure_callback = (
            lambda *_identity: RuntimeError("lookup unavailable")
        )

        outcome = await self.service.process_counter_offer(self.offer())

        self.assertEqual(
            outcome.amendment_result.status,
            BidAmendmentStatus.UNRESOLVED,
        )
        self.assertEqual(
            self.bidding_engine.pending_count("agent-1"),
            1,
        )
        self.adapter.amendment_lookup_failure_callback = None
        reconciled = await self.service.reconcile_unresolved(
            "agent-1",
            self.receipt.submission_id,
        )
        self.assertEqual(
            reconciled.amendment_result.status,
            BidAmendmentStatus.ALREADY_APPLIED,
        )

    async def test_concurrent_negotiations_are_serialized_for_one_submission(self):
        first, second = await asyncio.gather(
            self.service.process_counter_offer(
                self.offer("offer-a", amount="90")
            ),
            self.service.process_counter_offer(
                self.offer("offer-b", amount="92")
            ),
        )

        self.assertEqual(
            [first.amendment_result.status, second.amendment_result.status],
            [BidAmendmentStatus.AMENDED, BidAmendmentStatus.AMENDED],
        )
        self.assertEqual(
            second.amendment_result.receipt.previous_amount,
            first.amendment_result.receipt.updated_amount,
        )
        self.assertEqual(
            self.adapter.active_bid_amount(
                "agent-1",
                "task-1",
                self.receipt.submission_id,
            ),
            Decimal("92.00"),
        )
        self.assertEqual(self.bidding_engine.pending_count("agent-1"), 1)

    async def test_terminal_release_works_after_service_amendment(self):
        result = await self.service.process_counter_offer(self.offer())

        released = await self.bidding_engine.release_pending_bid(
            "agent-1",
            "task-1",
            self.receipt.submission_id,
        )
        await self.service.end_session("agent-1", self.receipt.submission_id)

        self.assertEqual(
            result.amendment_result.status,
            BidAmendmentStatus.AMENDED,
        )
        self.assertTrue(released)
        self.assertEqual(self.bidding_engine.pending_count("agent-1"), 0)


if __name__ == "__main__":
    unittest.main()
