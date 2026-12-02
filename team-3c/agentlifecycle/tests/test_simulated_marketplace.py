"""Tests for the submission-only simulated marketplace adapter."""

import asyncio
import unittest
from decimal import Decimal

from bidding.models import (
    BidProposal,
    BidSubmissionReason,
    BidSubmissionStatus,
)
from bidding.simulated_marketplace import SimulatedMarketplaceAdapter


def _proposal(
    *,
    agent_id: str = "agent-1",
    task_id: str = "task-1",
    proposal_id: str = "proposal-1",
) -> BidProposal:
    return BidProposal(
        agent_id=agent_id,
        task_id=task_id,
        bid_amount=Decimal("80.00"),
        bounty_amount=Decimal("100.00"),
        currency="SIM",
        proposal_id=proposal_id,
    )


class SimulatedMarketplaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_acceptance_returns_simulation_receipt_and_records_submission(self):
        adapter = SimulatedMarketplaceAdapter()

        result = await adapter.submit_bid(_proposal())

        self.assertEqual(result.status, BidSubmissionStatus.SUBMITTED)
        self.assertIsNotNone(result.receipt)
        self.assertEqual(result.receipt.status, "accepted")
        self.assertEqual(result.receipt.environment, "simulation")
        self.assertEqual(result.receipt.proposal_id, "proposal-1")
        self.assertEqual(result.receipt.submission_id, "sim-submission-000001")
        self.assertEqual(adapter.accepted_proposals, (_proposal(),))
        self.assertEqual(adapter.accepted_receipts, (result.receipt,))

    async def test_same_proposal_submission_returns_original_receipt(self):
        adapter = SimulatedMarketplaceAdapter()
        first = await adapter.submit_bid(_proposal())

        duplicate = await adapter.submit_bid(_proposal())

        self.assertEqual(duplicate.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(duplicate.receipt, first.receipt)
        self.assertEqual(len(adapter.accepted_receipts), 1)

    async def test_different_proposal_for_active_agent_task_is_rejected(self):
        adapter = SimulatedMarketplaceAdapter()
        await adapter.submit_bid(_proposal())

        conflict = await adapter.submit_bid(_proposal(proposal_id="proposal-2"))

        self.assertEqual(conflict.status, BidSubmissionStatus.REJECTED)
        self.assertEqual(
            conflict.issue.reason,
            BidSubmissionReason.CONFLICTING_ACTIVE_SUBMISSION,
        )
        self.assertIsNone(conflict.receipt)
        self.assertEqual(len(adapter.accepted_receipts), 1)

    async def test_concurrent_same_proposals_create_one_accepted_record(self):
        adapter = SimulatedMarketplaceAdapter()

        first, second = await asyncio.gather(
            adapter.submit_bid(_proposal()),
            adapter.submit_bid(_proposal()),
        )

        self.assertEqual(first.receipt, second.receipt)
        self.assertEqual(first.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(second.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(len(adapter.accepted_receipts), 1)

    async def test_configured_rejection_does_not_store_submission(self):
        adapter = SimulatedMarketplaceAdapter(
            rejection_callback=lambda _proposal: "controlled rejection"
        )

        result = await adapter.submit_bid(_proposal())

        self.assertEqual(result.status, BidSubmissionStatus.REJECTED)
        self.assertEqual(
            result.issue.reason,
            BidSubmissionReason.MARKETPLACE_REJECTED,
        )
        self.assertEqual(result.issue.message, "controlled rejection")
        self.assertEqual(adapter.accepted_receipts, ())
        self.assertEqual(adapter.accepted_proposals, ())

    async def test_configured_failure_raises_without_accepting_proposal(self):
        adapter = SimulatedMarketplaceAdapter(
            failure_callback=lambda _proposal: RuntimeError("controlled failure")
        )

        with self.assertRaisesRegex(RuntimeError, "controlled failure"):
            await adapter.submit_bid(_proposal())

        self.assertEqual(adapter.accepted_receipts, ())

    async def test_release_clears_active_duplicate_guard_but_keeps_history(self):
        adapter = SimulatedMarketplaceAdapter()
        accepted = await adapter.submit_bid(_proposal())

        released = await adapter.release_submission(
            "agent-1",
            "task-1",
            accepted.receipt.submission_id,
        )
        duplicate_release = await adapter.release_submission(
            "agent-1",
            "task-1",
            accepted.receipt.submission_id,
        )
        resubmitted = await adapter.submit_bid(_proposal())

        self.assertTrue(released)
        self.assertTrue(duplicate_release)
        self.assertEqual(resubmitted.status, BidSubmissionStatus.SUBMITTED)
        self.assertNotEqual(
            accepted.receipt.submission_id,
            resubmitted.receipt.submission_id,
        )
        self.assertEqual(len(adapter.accepted_receipts), 2)

    async def test_release_requires_matching_submission_id(self):
        adapter = SimulatedMarketplaceAdapter()
        accepted = await adapter.submit_bid(_proposal())

        released = await adapter.release_submission(
            "agent-1",
            "task-1",
            "stale-submission-id",
        )

        self.assertFalse(released)
        lookup = await adapter.find_submission(
            "agent-1",
            "task-1",
            accepted.receipt.proposal_id,
        )
        self.assertEqual(lookup.status.value, "found")

    async def test_lookup_returns_not_found_for_other_proposal_identity(self):
        adapter = SimulatedMarketplaceAdapter()
        await adapter.submit_bid(_proposal())

        lookup = await adapter.find_submission(
            "agent-1",
            "task-1",
            "other-proposal",
        )

        self.assertEqual(lookup.status.value, "not_found")
        self.assertIsNone(lookup.receipt)


if __name__ == "__main__":
    unittest.main()
