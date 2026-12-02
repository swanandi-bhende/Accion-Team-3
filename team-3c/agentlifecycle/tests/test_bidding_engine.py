"""Tests for stateful in-memory bid submission."""

import asyncio
import unittest

from bidding.engine import BiddingEngine
from bidding.models import (
    BidPolicyConfig,
    BidRequest,
    BidSubmissionReason,
    BidSubmissionStatus,
)
from bidding.simulated_marketplace import SimulatedMarketplaceAdapter
from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask


def _request(
    task_id: str,
    *,
    agent_id: str = "agent-1",
    bounty: float = 100.0,
    suitable: bool = True,
    status: str = "open",
    deadline: int | None = None,
) -> BidRequest:
    return BidRequest(
        agent_id=agent_id,
        task=MarketplaceTask(
            task_id=task_id,
            bounty_amount=bounty,
            status=status,
            deadline=deadline,
        ),
        decision=DecisionResult(task_id=task_id, suitable=suitable),
    )


class GatedMarketplaceAdapter(SimulatedMarketplaceAdapter):
    """Test adapter that pauses acceptance to expose concurrent callers."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.second_entered = asyncio.Event()
        self.allow_submit = asyncio.Event()
        self.calls = 0

    async def submit_bid(self, proposal):
        self.calls += 1
        self.entered.set()
        if self.calls >= 2:
            self.second_entered.set()
        await self.allow_submit.wait()
        return await super().submit_bid(proposal)


class CancellableMarketplaceAdapter(SimulatedMarketplaceAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.finish_submission = asyncio.Event()

    async def submit_bid(self, proposal):
        self.started.set()
        await self.finish_submission.wait()
        return await super().submit_bid(proposal)


class BiddingEngineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.marketplace = SimulatedMarketplaceAdapter()
        self.engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=2),
            self.marketplace,
            clock=lambda: 100,
        )

    async def test_successful_submission_records_simulation_receipt_as_pending(self):
        result = await self.engine.submit_bid(_request("task-1"))

        self.assertEqual(result.status, BidSubmissionStatus.SUBMITTED)
        self.assertIsNotNone(result.receipt)
        self.assertEqual(result.receipt.environment, "simulation")
        self.assertEqual(result.receipt.status, "accepted")
        self.assertEqual(self.engine.pending_count("agent-1"), 1)
        self.assertEqual(
            self.engine.pending_bids("agent-1"),
            (result.receipt,),
        )

    async def test_policy_no_bid_does_not_call_adapter_or_reserve_slot(self):
        result = await self.engine.submit_bid(
            _request("task-1", suitable=False)
        )

        self.assertEqual(result.status, BidSubmissionStatus.REJECTED)
        self.assertEqual(
            result.issue.reason,
            BidSubmissionReason.POLICY_REJECTED,
        )
        self.assertEqual(self.marketplace.accepted_receipts, ())
        self.assertEqual(self.engine.pending_count("agent-1"), 0)

    async def test_repeated_active_request_does_not_create_another_submission(self):
        first = await self.engine.submit_bid(_request("task-1"))
        repeated = await self.engine.submit_bid(_request("task-1"))

        self.assertEqual(first.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(repeated.status, BidSubmissionStatus.ALREADY_PENDING)
        self.assertEqual(len(self.marketplace.accepted_receipts), 1)
        self.assertEqual(self.engine.pending_count("agent-1"), 1)

    async def test_pending_limit_defers_and_does_not_count_deferred_bid(self):
        engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=1),
            self.marketplace,
            clock=lambda: 100,
        )

        accepted = await engine.submit_bid(_request("task-1"))
        deferred = await engine.submit_bid(_request("task-2"))

        self.assertEqual(accepted.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(deferred.status, BidSubmissionStatus.DEFERRED)
        self.assertEqual(
            deferred.issue.reason,
            BidSubmissionReason.PENDING_LIMIT_REACHED,
        )
        self.assertEqual(engine.pending_count("agent-1"), 1)
        self.assertEqual(len(self.marketplace.accepted_receipts), 1)

    async def test_pending_limits_are_independent_per_agent(self):
        engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=1),
            self.marketplace,
            clock=lambda: 100,
        )

        first = await engine.submit_bid(_request("task-1", agent_id="agent-1"))
        second = await engine.submit_bid(_request("task-2", agent_id="agent-2"))

        self.assertEqual(first.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(second.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(engine.pending_count("agent-1"), 1)
        self.assertEqual(engine.pending_count("agent-2"), 1)

    async def test_simulator_rejection_does_not_reserve_slot(self):
        rejecting = SimulatedMarketplaceAdapter(
            rejection_callback=lambda _proposal: "test rejection"
        )
        engine = BiddingEngine(
            BidPolicyConfig(),
            rejecting,
            clock=lambda: 100,
        )

        result = await engine.submit_bid(_request("task-1"))

        self.assertEqual(result.status, BidSubmissionStatus.REJECTED)
        self.assertEqual(
            result.issue.reason,
            BidSubmissionReason.MARKETPLACE_REJECTED,
        )
        self.assertEqual(engine.pending_count("agent-1"), 0)

    async def test_adapter_exception_is_failed_and_does_not_reserve_slot(self):
        def fail(_proposal):
            return RuntimeError("controlled failure")

        failing = SimulatedMarketplaceAdapter(failure_callback=fail)
        engine = BiddingEngine(
            BidPolicyConfig(),
            failing,
            clock=lambda: 100,
        )

        result = await engine.submit_bid(_request("task-1"))

        self.assertEqual(result.status, BidSubmissionStatus.FAILED)
        self.assertEqual(
            result.issue.reason,
            BidSubmissionReason.ADAPTER_FAILURE,
        )
        self.assertEqual(engine.pending_count("agent-1"), 0)
        self.assertEqual(failing.accepted_receipts, ())

    async def test_lost_acceptance_response_is_recovered_by_receipt_lookup(self):
        lost = SimulatedMarketplaceAdapter(
            response_failure_callback=lambda _proposal: RuntimeError(
                "response lost"
            )
        )
        engine = BiddingEngine(
            BidPolicyConfig(),
            lost,
            clock=lambda: 100,
        )

        result = await engine.submit_bid(_request("task-1"))

        self.assertEqual(result.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(result.receipt, lost.accepted_receipts[0])
        self.assertEqual(len(lost.accepted_receipts), 1)
        self.assertEqual(engine.pending_count("agent-1"), 1)
        self.assertEqual(engine.pending_bids("agent-1"), (result.receipt,))

    async def test_unknown_outcome_remains_unresolved_and_reserves_capacity(self):
        unknown = SimulatedMarketplaceAdapter(
            response_failure_callback=lambda _proposal: RuntimeError(
                "response lost"
            ),
            lookup_failure_callback=lambda *_identity: RuntimeError(
                "lookup unavailable"
            ),
        )
        engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=1),
            unknown,
            clock=lambda: 100,
        )

        result = await engine.submit_bid(_request("task-1"))
        other = await engine.submit_bid(_request("task-2"))

        self.assertEqual(result.status, BidSubmissionStatus.UNRESOLVED)
        self.assertEqual(
            result.issue.reason,
            BidSubmissionReason.SUBMISSION_OUTCOME_UNKNOWN,
        )
        self.assertEqual(other.status, BidSubmissionStatus.DEFERRED)
        self.assertEqual(engine.pending_count("agent-1"), 1)
        self.assertEqual(engine.pending_bids("agent-1"), ())

    async def test_unresolved_attempt_can_be_reconciled_later(self):
        lookups = {"fail": True}

        def lookup_failure(*_identity):
            if lookups["fail"]:
                return RuntimeError("lookup unavailable")
            return None

        marketplace = SimulatedMarketplaceAdapter(
            response_failure_callback=lambda _proposal: RuntimeError(
                "response lost"
            ),
            lookup_failure_callback=lookup_failure,
        )
        engine = BiddingEngine(
            BidPolicyConfig(),
            marketplace,
            clock=lambda: 100,
        )
        first = await engine.submit_bid(_request("task-1"))
        lookups["fail"] = False

        reconciled = await engine.reconcile_unresolved("agent-1", "task-1")

        self.assertEqual(first.status, BidSubmissionStatus.UNRESOLVED)
        self.assertEqual(reconciled.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(reconciled.receipt, marketplace.accepted_receipts[0])
        self.assertEqual(engine.pending_count("agent-1"), 1)

    async def test_reconciliation_of_definite_nonacceptance_releases_reserved_slot(self):
        lookups = {"fail": True}

        def lookup_failure(*_identity):
            if lookups["fail"]:
                return RuntimeError("lookup unavailable")
            return None

        marketplace = SimulatedMarketplaceAdapter(
            failure_callback=lambda proposal: (
                RuntimeError("failed before acceptance")
                if proposal.task_id == "task-1"
                else None
            ),
            lookup_failure_callback=lookup_failure,
        )
        engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=1),
            marketplace,
            clock=lambda: 100,
        )
        first = await engine.submit_bid(_request("task-1"))
        lookups["fail"] = False

        reconciled = await engine.reconcile_unresolved("agent-1", "task-1")

        self.assertEqual(first.status, BidSubmissionStatus.UNRESOLVED)
        self.assertEqual(reconciled.status, BidSubmissionStatus.FAILED)
        self.assertEqual(engine.pending_count("agent-1"), 0)
        retried = await engine.submit_bid(_request("task-2"))
        self.assertEqual(retried.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(engine.pending_count("agent-1"), 1)

    async def test_invalid_receipt_and_failed_lookup_remain_unresolved(self):
        class InvalidReceiptAdapter(SimulatedMarketplaceAdapter):
            async def submit_bid(self, proposal):
                result = await super().submit_bid(proposal)
                invalid_receipt = result.receipt.model_copy(
                    update={"proposal_id": "different-proposal"}
                )
                return result.model_copy(update={"receipt": invalid_receipt})

        adapter = InvalidReceiptAdapter(
            lookup_failure_callback=lambda *_identity: RuntimeError(
                "lookup unavailable"
            )
        )
        engine = BiddingEngine(
            BidPolicyConfig(),
            adapter,
            clock=lambda: 100,
        )

        result = await engine.submit_bid(_request("task-1"))

        self.assertEqual(result.status, BidSubmissionStatus.UNRESOLVED)
        self.assertEqual(engine.pending_count("agent-1"), 1)
        self.assertEqual(engine.pending_bids("agent-1"), ())

    async def test_cancellation_keeps_reservation_until_submission_is_reconciled(self):
        marketplace = CancellableMarketplaceAdapter()
        engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=1),
            marketplace,
            clock=lambda: 100,
        )
        task = asyncio.create_task(engine.submit_bid(_request("task-1")))
        await marketplace.started.wait()

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        self.assertEqual(engine.pending_count("agent-1"), 1)
        self.assertEqual(engine.pending_bids("agent-1"), ())
        marketplace.finish_submission.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        recovered = await engine.reconcile_unresolved("agent-1", "task-1")

        self.assertEqual(recovered.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(len(marketplace.accepted_receipts), 1)
        self.assertEqual(engine.pending_count("agent-1"), 1)

    async def test_expired_task_is_rejected_without_submission(self):
        result = await self.engine.submit_bid(
            _request("task-1", deadline=99)
        )

        self.assertEqual(result.status, BidSubmissionStatus.REJECTED)
        self.assertEqual(result.issue.reason, BidSubmissionReason.POLICY_REJECTED)
        self.assertEqual(self.engine.pending_count("agent-1"), 0)
        self.assertEqual(self.marketplace.accepted_receipts, ())

    async def test_task_eligibility_is_rechecked_before_adapter_submission(self):
        times = iter((10, 100))
        marketplace = SimulatedMarketplaceAdapter()
        engine = BiddingEngine(
            BidPolicyConfig(),
            marketplace,
            clock=lambda: next(times),
        )

        result = await engine.submit_bid(
            _request("task-1", deadline=50)
        )

        self.assertEqual(result.status, BidSubmissionStatus.REJECTED)
        self.assertEqual(
            result.issue.policy_rejections[0].reason.value,
            "deadline_expired",
        )
        self.assertEqual(engine.pending_count("agent-1"), 0)
        self.assertEqual(marketplace.accepted_receipts, ())

    async def test_concurrent_duplicate_requests_only_submit_once(self):
        marketplace = GatedMarketplaceAdapter()
        engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=3),
            marketplace,
            clock=lambda: 100,
        )
        first_task = asyncio.create_task(engine.submit_bid(_request("task-1")))
        await marketplace.entered.wait()
        second_task = asyncio.create_task(engine.submit_bid(_request("task-1")))
        await asyncio.sleep(0)
        marketplace.allow_submit.set()

        first, second = await asyncio.gather(first_task, second_task)

        self.assertCountEqual(
            [first.status, second.status],
            [
                BidSubmissionStatus.SUBMITTED,
                BidSubmissionStatus.ALREADY_PENDING,
            ],
        )
        self.assertEqual(marketplace.calls, 1)
        self.assertEqual(len(marketplace.accepted_receipts), 1)
        self.assertEqual(engine.pending_count("agent-1"), 1)

    async def test_concurrent_tasks_cannot_exceed_pending_limit(self):
        marketplace = GatedMarketplaceAdapter()
        engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=1),
            marketplace,
            clock=lambda: 100,
        )
        first_task = asyncio.create_task(engine.submit_bid(_request("task-1")))
        await marketplace.entered.wait()
        second_task = asyncio.create_task(engine.submit_bid(_request("task-2")))
        await asyncio.sleep(0)
        marketplace.allow_submit.set()

        first, second = await asyncio.gather(first_task, second_task)

        self.assertCountEqual(
            [first.status, second.status],
            [BidSubmissionStatus.SUBMITTED, BidSubmissionStatus.DEFERRED],
        )
        self.assertEqual(engine.pending_count("agent-1"), 1)
        self.assertEqual(len(marketplace.accepted_receipts), 1)

    async def test_different_agents_submit_without_sharing_a_lock(self):
        marketplace = GatedMarketplaceAdapter()
        engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=1),
            marketplace,
            clock=lambda: 100,
        )
        first_task = asyncio.create_task(
            engine.submit_bid(_request("task-1", agent_id="agent-1"))
        )
        await marketplace.entered.wait()
        second_task = asyncio.create_task(
            engine.submit_bid(_request("task-2", agent_id="agent-2"))
        )
        await asyncio.wait_for(marketplace.second_entered.wait(), timeout=1)
        marketplace.allow_submit.set()

        first, second = await asyncio.gather(first_task, second_task)

        self.assertEqual(first.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(second.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(marketplace.calls, 2)
        self.assertEqual(engine.pending_count("agent-1"), 1)
        self.assertEqual(engine.pending_count("agent-2"), 1)

    async def test_terminal_release_frees_slot_for_another_task(self):
        engine = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=1),
            self.marketplace,
            clock=lambda: 100,
        )
        await engine.submit_bid(_request("task-1"))

        first_receipt = engine.pending_bids("agent-1")[0]
        released = await engine.release_pending_bid(
            "agent-1",
            "task-1",
            first_receipt.submission_id,
        )
        next_result = await engine.submit_bid(_request("task-2"))

        self.assertTrue(released)
        self.assertEqual(engine.pending_count("agent-1"), 1)
        self.assertEqual(next_result.status, BidSubmissionStatus.SUBMITTED)

    async def test_duplicate_terminal_release_is_harmless(self):
        result = await self.engine.submit_bid(_request("task-1"))

        released = await self.engine.release_pending_bid(
            "agent-1",
            "task-1",
            result.receipt.submission_id,
        )
        duplicate = await self.engine.release_pending_bid(
            "agent-1",
            "task-1",
            result.receipt.submission_id,
        )

        self.assertTrue(released)
        self.assertFalse(duplicate)
        self.assertEqual(self.engine.pending_count("agent-1"), 0)

    async def test_stale_terminal_release_cannot_remove_newer_submission(self):
        first = await self.engine.submit_bid(_request("task-1"))
        self.assertTrue(await self.engine.release_pending_bid(
            "agent-1",
            "task-1",
            first.receipt.submission_id,
        ))
        second = await self.engine.submit_bid(_request("task-1"))

        stale_release = await self.engine.release_pending_bid(
            "agent-1",
            "task-1",
            first.receipt.submission_id,
        )

        self.assertFalse(stale_release)
        self.assertEqual(self.engine.pending_bids("agent-1"), (second.receipt,))
        self.assertEqual(self.engine.pending_count("agent-1"), 1)

    async def test_release_of_unknown_task_does_not_change_pending_state(self):
        await self.engine.submit_bid(_request("task-1"))

        released = await self.engine.release_pending_bid(
            "agent-1",
            "missing",
            "unknown-submission",
        )

        self.assertFalse(released)
        self.assertEqual(self.engine.pending_count("agent-1"), 1)


if __name__ == "__main__":
    unittest.main()
