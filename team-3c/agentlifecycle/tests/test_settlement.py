"""Tests for terminal settlement of finalized simulated auctions."""

import asyncio
import time
import unittest
from decimal import Decimal

from bidding.auction import AuctionEngine
from bidding.engine import BiddingEngine
from bidding.models import (
    AuctionConfig,
    AuctionParticipantResult,
    AuctionParticipantSnapshot,
    AuctionResult,
    AuctionSettlementStatus,
    AuctionState,
    AuctionStatus,
    AuctionWinner,
    BidPolicyConfig,
    BidRequest,
    BidSubmissionStatus,
    CounterOffer,
    NegotiationPolicyConfig,
    NegotiationStatus,
    ParticipantReleaseStatus,
)
from bidding.negotiation import NegotiationEngine
from bidding.negotiation_service import NegotiationAmendmentService
from bidding.settlement import AuctionSettlementService
from bidding.simulated_marketplace import SimulatedMarketplaceAdapter
from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask


class ControlledReleaseMarketplace(SimulatedMarketplaceAdapter):
    def __init__(self, *, first_mode=None, **kwargs):
        super().__init__(**kwargs)
        self.first_mode = first_mode
        self.release_calls = []
        self.release_entered = asyncio.Event()
        self.allow_release = asyncio.Event()

    async def release_submission(self, agent_id, task_id, submission_id):
        identity = (agent_id, task_id, submission_id)
        self.release_calls.append(identity)
        self.release_entered.set()
        mode = self.first_mode
        if mode == "wait":
            await self.allow_release.wait()
        elif mode == "fail_once" and len(self.release_calls) == 1:
            return False
        elif mode == "lost_response_once" and len(self.release_calls) == 1:
            await super().release_submission(*identity)
            return False
        return await super().release_submission(*identity)


class WrongCurrencySnapshotMarketplace(ControlledReleaseMarketplace):
    async def finalize_auction(self, task_id, confirmed_submission_ids):
        snapshots = await super().finalize_auction(
            task_id,
            confirmed_submission_ids,
        )
        if snapshots is None:
            return None
        return tuple(
            snapshot.model_copy(update={"currency": "OTHER"})
            for snapshot in snapshots
        )


class AuctionSettlementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = int(time.time())
        self.marketplace = ControlledReleaseMarketplace(
            clock=lambda: self.now,
        )
        self.bidding = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=5),
            self.marketplace,
            clock=lambda: self.now,
        )
        self.auctions = AuctionEngine(
            self.bidding,
            clock=lambda: self.now,
        )
        self.settlement = AuctionSettlementService(
            self.auctions,
            self.bidding,
        )

    def _task(self, task_id="task-1"):
        return MarketplaceTask(
            task_id=task_id,
            bounty_amount=100,
            deadline=self.now + 600,
            status="open",
        )

    async def _open(self, task_id="task-1"):
        await self.auctions.open_auction(
            AuctionConfig(
                task_id=task_id,
                bounty_amount=Decimal("100"),
                currency="SIM",
                deadline=self.now + 300,
            )
        )

    async def _bid(self, agent_id, task_id="task-1"):
        return await self.bidding.submit_bid(
            BidRequest(
                agent_id=agent_id,
                task=self._task(task_id),
                decision=DecisionResult(task_id=task_id, suitable=True),
            )
        )

    async def _finalize(self, task_id="task-1"):
        await self.auctions.close_auction(task_id)
        return await self.auctions.finalize_auction(task_id)

    async def test_winner_losers_release_and_keep_finalized_result(self):
        await self._open()
        await self._bid("agent-a")
        await self._bid("agent-b")
        await self._bid("agent-c")
        finalized = await self._finalize()

        result = await self.settlement.settle("task-1")

        self.assertEqual(result.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(self.bidding.pending_count("agent-a"), 0)
        self.assertEqual(self.bidding.pending_count("agent-b"), 0)
        self.assertEqual(self.bidding.pending_count("agent-c"), 0)
        outcomes = {
            outcome.agent_id: outcome.result
            for outcome in result.settlement.participants
        }
        self.assertEqual(outcomes[finalized.winner.agent_id], AuctionParticipantResult.WINNER)
        self.assertEqual(
            sum(value == AuctionParticipantResult.LOSER for value in outcomes.values()),
            2,
        )
        self.assertEqual(self.auctions.get_auction_state("task-1").result, finalized)
        self.assertEqual(result.settlement.auction_result, finalized)

    async def test_no_winner_auction_settles_explicitly(self):
        await self._open()
        finalized = await self._finalize()

        settled = await self.settlement.settle("task-1")

        self.assertIsNone(finalized.winner)
        self.assertEqual(settled.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(settled.settlement.participants, ())

    async def test_repeated_settlement_is_idempotent(self):
        await self._open()
        await self._bid("agent-a")
        await self._bid("agent-b")
        await self._finalize()

        first = await self.settlement.settle("task-1")
        calls_after_first = len(self.marketplace.release_calls)
        second = await self.settlement.settle("task-1")

        self.assertEqual(second, first)
        self.assertEqual(len(self.marketplace.release_calls), calls_after_first)

    async def test_partial_release_failure_retries_only_unresolved_submission(self):
        await self._open()
        await self._bid("agent-a")
        await self._bid("agent-b")
        await self._finalize()
        self.marketplace.first_mode = "fail_once"

        first = await self.settlement.settle("task-1")
        first_calls = tuple(self.marketplace.release_calls)
        second = await self.settlement.settle("task-1")

        self.assertEqual(first.status, AuctionSettlementStatus.UNRESOLVED)
        self.assertEqual(second.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(len(self.marketplace.release_calls), len(first_calls) + 1)
        self.assertEqual(self.marketplace.release_calls[-1], first_calls[0])

    async def test_lost_release_response_is_unresolved_until_retried(self):
        await self._open()
        await self._bid("agent-a")
        await self._finalize()
        self.marketplace.first_mode = "lost_response_once"

        first = await self.settlement.settle("task-1")
        second = await self.settlement.settle("task-1")

        self.assertEqual(first.status, AuctionSettlementStatus.UNRESOLVED)
        self.assertNotEqual(first.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(second.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(self.bidding.pending_count("agent-a"), 0)

    async def test_excluded_submission_is_historically_recorded_and_released(self):
        marketplace = WrongCurrencySnapshotMarketplace(
            clock=lambda: self.now,
        )
        bidding = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=5),
            marketplace,
            clock=lambda: self.now,
        )
        auctions = AuctionEngine(bidding, clock=lambda: self.now)
        await auctions.open_auction(
            AuctionConfig(
                task_id="task-1",
                bounty_amount=Decimal("100"),
                currency="SIM",
                deadline=self.now + 300,
            )
        )
        await bidding.submit_bid(
            BidRequest(
                agent_id="agent-a",
                task=self._task(),
                decision=DecisionResult(task_id="task-1", suitable=True),
            )
        )
        await auctions.close_auction("task-1")
        finalized = await auctions.finalize_auction("task-1")
        terminal = AuctionSettlementService(auctions, bidding)

        settled = await terminal.settle("task-1")

        self.assertEqual(settled.status, AuctionSettlementStatus.SETTLED)
        excluded, = settled.settlement.participants
        self.assertEqual(excluded.result, AuctionParticipantResult.EXCLUDED)
        self.assertEqual(excluded.final_amount, Decimal("80.00"))
        self.assertEqual(excluded.currency, "OTHER")
        self.assertEqual(excluded.submission_id, finalized.rejection_reasons[0].submission_id)
        self.assertEqual(bidding.pending_count("agent-a"), 0)

    async def test_concurrent_settlement_calls_apply_terminal_effects_once(self):
        await self._open()
        await self._bid("agent-a")
        await self._bid("agent-b")
        await self._finalize()

        first, second = await asyncio.gather(
            self.settlement.settle("task-1"),
            self.settlement.settle("task-1"),
        )

        self.assertEqual(first.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(second.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(len(self.marketplace.release_calls), 2)

    async def test_cancellation_keeps_release_explicitly_unresolved(self):
        await self._open()
        await self._bid("agent-a")
        await self._finalize()
        self.marketplace.first_mode = "wait"
        task = asyncio.create_task(self.settlement.settle("task-1"))
        await asyncio.wait_for(self.marketplace.release_entered.wait(), timeout=1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        saved = self.settlement.get_settlement("task-1")
        self.assertEqual(saved.status, AuctionSettlementStatus.UNRESOLVED)
        self.assertEqual(
            saved.participants[0].release_status,
            ParticipantReleaseStatus.UNRESOLVED,
        )

        self.marketplace.first_mode = None
        retried = await self.settlement.settle("task-1")
        self.assertEqual(retried.status, AuctionSettlementStatus.SETTLED)

    async def test_stale_settlement_identity_cannot_release_newer_submission(self):
        old = await self._bid("agent-a")
        snapshot = AuctionParticipantSnapshot(
            agent_id="agent-a",
            task_id="task-1",
            submission_id=old.receipt.submission_id,
            bid_amount=Decimal("80"),
            bounty_amount=Decimal("100"),
            currency="SIM",
            revision=0,
            submitted_at=self.now,
        )
        result = AuctionResult(
            task_id="task-1",
            bounty_amount=Decimal("100"),
            currency="SIM",
            winner=AuctionWinner(
                agent_id="agent-a",
                submission_id=old.receipt.submission_id,
                winning_amount=Decimal("80"),
                currency="SIM",
                selection_reason="test",
            ),
            participants=(snapshot,),
        )
        self.assertTrue(
            await self.bidding.release_pending_bid(
                "agent-a",
                "task-1",
                old.receipt.submission_id,
            )
        )
        newer = await self._bid("agent-a")
        self.auctions._auctions["task-1"] = AuctionState(
            config=AuctionConfig(
                task_id="task-1",
                bounty_amount=Decimal("100"),
                currency="SIM",
                deadline=self.now + 300,
            ),
            status=AuctionStatus.FINALIZED,
            participants=(snapshot,),
            result=result,
        )

        settled = await self.settlement.settle("task-1")

        self.assertEqual(settled.status, AuctionSettlementStatus.UNRESOLVED)
        self.assertEqual(
            settled.settlement.participants[0].release_status,
            ParticipantReleaseStatus.UNRESOLVED,
        )
        self.assertEqual(self.bidding.pending_bids("agent-a"), (newer.receipt,))

    async def test_negotiation_session_closes_and_late_offer_is_rejected(self):
        await self._open()
        accepted = await self._bid("agent-a")
        negotiation = NegotiationEngine(
            NegotiationPolicyConfig(),
            clock=lambda: self.now,
        )
        service = NegotiationAmendmentService(negotiation, self.marketplace)
        service.register_submission(
            accepted.receipt,
            bounty_amount=Decimal("100"),
            current_bid_amount=Decimal("80.00"),
            currency="SIM",
            task_deadline=self.now + 600,
        )
        finalized = await self._finalize()
        terminal = AuctionSettlementService(
            self.auctions,
            self.bidding,
            negotiation=service,
        )

        settled = await terminal.settle("task-1")
        late = await service.process_counter_offer(
            CounterOffer(
                counter_offer_id="late-offer",
                agent_id="agent-a",
                task_id="task-1",
                submission_id=accepted.receipt.submission_id,
                proposed_amount=Decimal("70"),
                currency="SIM",
                negotiation_deadline=self.now + 100,
            )
        )

        self.assertEqual(settled.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(late.negotiation_decision.status, NegotiationStatus.INVALID)
        self.assertEqual(
            self.marketplace.active_bid_amount(
                "agent-a",
                "task-1",
                finalized.winner.submission_id,
            ),
            None,
        )

    async def test_multiple_independent_auctions_settle_independently(self):
        await self._open("task-1")
        await self._open("task-2")
        await self._bid("agent-a", "task-1")
        await self._bid("agent-a", "task-2")
        await self._finalize("task-1")
        await self._finalize("task-2")

        first = await self.settlement.settle("task-1")

        self.assertEqual(first.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(self.bidding.pending_count("agent-a"), 1)
        second = await self.settlement.settle("task-2")
        self.assertEqual(second.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(self.bidding.pending_count("agent-a"), 0)

    async def test_settlement_requires_an_already_finalized_auction(self):
        await self._open()
        with self.assertRaises(ValueError):
            await self.settlement.settle("task-1")


if __name__ == "__main__":
    unittest.main()
