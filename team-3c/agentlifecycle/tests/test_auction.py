"""Tests for the independent simulated auction lifecycle."""

import asyncio
import time
import unittest
from decimal import Decimal

from bidding.auction import AuctionEngine
from bidding.engine import BiddingEngine
from bidding.models import (
    AuctionConfig,
    AuctionNoWinnerReason,
    AuctionRejectionReason,
    AuctionStatus,
    BidAmendmentRequest,
    BidPolicyConfig,
    BidRequest,
    BidSubmissionStatus,
    CounterOffer,
    NegotiationPolicyConfig,
)
from bidding.negotiation import NegotiationEngine
from bidding.negotiation_service import NegotiationAmendmentService
from bidding.simulated_marketplace import SimulatedMarketplaceAdapter
from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask


class ModifiedSnapshotMarketplace(SimulatedMarketplaceAdapter):
    """Inject malformed snapshot rows to exercise auction validation."""

    def __init__(self, transform):
        super().__init__()
        self.transform = transform

    async def snapshot_active_submissions(self, task_id, confirmed_submission_ids):
        snapshots = await super().snapshot_active_submissions(
            task_id,
            confirmed_submission_ids,
        )
        return tuple(self.transform(snapshot) for snapshot in snapshots)

    async def finalize_auction(self, task_id, confirmed_submission_ids):
        snapshots = await super().finalize_auction(
            task_id,
            confirmed_submission_ids,
        )
        if snapshots is None:
            return None
        return tuple(self.transform(snapshot) for snapshot in snapshots)


class DuplicateFinalSnapshotMarketplace(SimulatedMarketplaceAdapter):
    async def finalize_auction(self, task_id, confirmed_submission_ids):
        snapshots = await super().finalize_auction(
            task_id,
            confirmed_submission_ids,
        )
        if snapshots is None:
            return None
        return (*snapshots, *snapshots[:1])


class AuctionEngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = int(time.time())
        self.marketplace = SimulatedMarketplaceAdapter(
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

    def config(self, task_id="task-1", *, deadline=None, bounty="100", currency="SIM"):
        return AuctionConfig(
            task_id=task_id,
            bounty_amount=Decimal(bounty),
            currency=currency,
            deadline=self.now + 600 if deadline is None else deadline,
        )

    async def open(self, task_id="task-1", **kwargs):
        return await self.auctions.open_auction(
            self.config(task_id, **kwargs)
        )

    async def bid(
        self,
        agent_id,
        task_id="task-1",
        *,
        bounty=100.0,
        deadline=None,
    ):
        task = MarketplaceTask(
            task_id=task_id,
            bounty_amount=bounty,
            deadline=self.now + 3600 if deadline is None else deadline,
            status="open",
        )
        return await self.bidding.submit_bid(
            BidRequest(
                agent_id=agent_id,
                task=task,
                decision=DecisionResult(task_id=task_id, suitable=True),
            )
        )

    async def finalize(self, task_id="task-1"):
        await self.auctions.close_auction(task_id)
        return await self.auctions.finalize_auction(task_id)

    async def test_auction_creation_opens_marketplace_lifecycle(self):
        state = await self.open()

        self.assertEqual(state.status, AuctionStatus.OPEN)
        self.assertEqual(state.config.task_id, "task-1")
        self.assertEqual(state.config.environment, "simulation")
        self.assertFalse(await self.marketplace.open_auction("task-1"))

    async def test_multiple_agents_compete_for_one_task(self):
        await self.open()
        first = await self.bid("agent-a")
        second = await self.bid("agent-b")

        participants = await self.auctions.collect_bids("task-1")
        result = await self.finalize()

        self.assertEqual(first.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(second.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(len(participants), 2)
        self.assertEqual(result.winner.agent_id, "agent-a")

    async def test_lowest_valid_bid_wins(self):
        await self.open()
        await self.bid("agent-a")
        second = await self.bid("agent-b")
        amendment = await self.marketplace.amend_bid(
            BidAmendmentRequest(
                agent_id="agent-b",
                task_id="task-1",
                submission_id=second.receipt.submission_id,
                counter_offer_id="lower-bid",
                expected_previous_amount=Decimal("80.00"),
                expected_revision=0,
                proposed_amount=Decimal("65"),
                currency="SIM",
            )
        )
        result = await self.finalize()

        self.assertEqual(amendment.status.value, "amended")
        self.assertEqual(result.winner.agent_id, "agent-b")
        self.assertEqual(result.winner.winning_amount, Decimal("65"))

    async def test_ties_use_stable_agent_then_submission_order(self):
        await self.open()
        zulu = await self.bid("zulu")
        alpha = await self.bid("alpha")

        result = await self.finalize()

        self.assertEqual(zulu.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(alpha.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(result.winner.agent_id, "alpha")
        self.assertIn("agent_id", result.winner.selection_reason)

    async def test_no_valid_bids_returns_explicit_no_winner(self):
        await self.open()

        result = await self.finalize()

        self.assertIsNone(result.winner)
        self.assertEqual(
            result.no_winner_reason,
            AuctionNoWinnerReason.NO_VALID_BIDS,
        )

    async def test_wrong_task_snapshot_is_rejected(self):
        marketplace = ModifiedSnapshotMarketplace(
            lambda snapshot: snapshot.model_copy(update={"task_id": "wrong"})
        )
        bidding = BiddingEngine(BidPolicyConfig(), marketplace, clock=lambda: self.now)
        auctions = AuctionEngine(bidding, clock=lambda: self.now)
        await auctions.open_auction(self.config())
        await bidding.submit_bid(
            BidRequest(
                agent_id="agent-1",
                task=MarketplaceTask(
                    task_id="task-1",
                    bounty_amount=100.0,
                    status="open",
                ),
                decision=DecisionResult(task_id="task-1", suitable=True),
            )
        )

        participants = await auctions.collect_bids("task-1")

        self.assertEqual(participants, ())
        self.assertEqual(
            auctions.get_auction_state("task-1").rejections[0].reason,
            AuctionRejectionReason.TASK_MISMATCH,
        )

    async def test_currency_mismatch_is_rejected(self):
        marketplace = ModifiedSnapshotMarketplace(
            lambda snapshot: snapshot.model_copy(update={"currency": "USD"})
        )
        bidding = BiddingEngine(BidPolicyConfig(), marketplace, clock=lambda: self.now)
        auctions = AuctionEngine(bidding, clock=lambda: self.now)
        await auctions.open_auction(self.config())
        await bidding.submit_bid(
            BidRequest(
                agent_id="agent-1",
                task=MarketplaceTask(
                    task_id="task-1",
                    bounty_amount=100.0,
                    status="open",
                ),
                decision=DecisionResult(task_id="task-1", suitable=True),
            )
        )

        result = await self.finalize_with(auctions)

        self.assertIsNone(result.winner)
        state = auctions.get_auction_state("task-1")
        self.assertTrue(
            any(
                rejection.reason == AuctionRejectionReason.CURRENCY_MISMATCH
                for rejection in state.rejections
            )
        )

    async def test_expired_auction_deadline_has_no_winner_without_auto_close(self):
        await self.open(deadline=self.now)

        self.assertEqual(
            self.auctions.get_auction_state("task-1").status,
            AuctionStatus.OPEN,
        )
        self.assertEqual(await self.auctions.collect_bids("task-1"), ())
        self.assertEqual(
            self.auctions.get_auction_state("task-1").status,
            AuctionStatus.OPEN,
        )
        result = await self.finalize()

        self.assertIsNone(result.winner)
        self.assertEqual(
            result.no_winner_reason,
            AuctionNoWinnerReason.AUCTION_DEADLINE_EXPIRED,
        )

    async def test_pre_deadline_bid_remains_eligible_when_finalized_later(self):
        deadline = self.now + 1
        await self.open(deadline=deadline)
        accepted = await self.bid("agent-1")
        self.now += 2

        result = await self.finalize()

        self.assertEqual(accepted.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(result.winner.agent_id, "agent-1")

    async def test_submission_after_auction_deadline_is_rejected(self):
        await self.open(deadline=self.now + 1)
        self.now += 2

        rejected = await self.bid("late-agent")
        result = await self.finalize()

        self.assertEqual(rejected.status, BidSubmissionStatus.REJECTED)
        self.assertEqual(rejected.issue.reason.value, "auction_deadline_expired")
        self.assertIsNone(result.winner)

    async def test_expired_task_submission_is_not_eligible(self):
        await self.open()

        rejected = await self.bid("agent-1", deadline=self.now)
        result = await self.finalize()

        self.assertEqual(rejected.status, BidSubmissionStatus.REJECTED)
        self.assertIsNone(result.winner)
        self.assertEqual(
            result.no_winner_reason,
            AuctionNoWinnerReason.NO_VALID_BIDS,
        )

    async def test_duplicate_submission_is_not_a_second_participant(self):
        await self.open()
        first = await self.bid("agent-1")
        duplicate = await self.bid("agent-1")
        participants = await self.auctions.collect_bids("task-1")

        self.assertEqual(first.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(duplicate.status, BidSubmissionStatus.ALREADY_PENDING)
        self.assertEqual(len(participants), 1)

    async def test_finalization_ignores_duplicate_marketplace_participants(self):
        marketplace = DuplicateFinalSnapshotMarketplace(
            clock=lambda: self.now,
        )
        bidding = BiddingEngine(
            BidPolicyConfig(max_pending_bids_per_agent=5),
            marketplace,
            clock=lambda: self.now,
        )
        auctions = AuctionEngine(bidding, clock=lambda: self.now)
        config = self.config()
        await auctions.open_auction(config)
        task = MarketplaceTask(
            task_id=config.task_id,
            bounty_amount=100,
            deadline=self.now + 3600,
            status="open",
        )
        await bidding.submit_bid(
            BidRequest(
                agent_id="agent-1",
                task=task,
                decision=DecisionResult(task_id=config.task_id, suitable=True),
            )
        )
        await auctions.close_auction(config.task_id)

        result = await auctions.finalize_auction(config.task_id)

        self.assertEqual(result.winner.agent_id, "agent-1")
        self.assertEqual(
            sum(
                rejection.reason == AuctionRejectionReason.DUPLICATE_PARTICIPANT
                for rejection in result.rejection_reasons
            ),
            1,
        )

    async def test_amended_amount_is_used_for_winner_selection(self):
        await self.open()
        agent_a = await self.bid("agent-a")
        agent_b = await self.bid("agent-b")
        negotiation = NegotiationEngine(
            NegotiationPolicyConfig(),
            clock=lambda: self.now,
        )
        service = NegotiationAmendmentService(negotiation, self.marketplace)
        service.register_submission(
            agent_b.receipt,
            bounty_amount=Decimal("100"),
            current_bid_amount=Decimal("80.00"),
            currency="SIM",
            task_deadline=self.now + 3600,
        )
        outcome = await service.process_counter_offer(
            CounterOffer(
                counter_offer_id="lower-agent-b",
                agent_id="agent-b",
                task_id="task-1",
                submission_id=agent_b.receipt.submission_id,
                proposed_amount=Decimal("60"),
                currency="SIM",
                negotiation_deadline=self.now + 300,
            )
        )
        result = await self.finalize()

        self.assertEqual(outcome.amendment_result.status.value, "amended")
        self.assertEqual(agent_a.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(result.winner.agent_id, "agent-b")
        self.assertEqual(result.winner.winning_amount, Decimal("60.00"))

    async def test_released_submission_is_excluded(self):
        await self.open()
        accepted = await self.bid("agent-1")
        await self.bidding.release_pending_bid(
            "agent-1",
            "task-1",
            accepted.receipt.submission_id,
        )

        result = await self.finalize()

        self.assertIsNone(result.winner)
        self.assertEqual(
            result.no_winner_reason,
            AuctionNoWinnerReason.NO_VALID_BIDS,
        )

    async def test_stale_submission_cannot_impersonate_replacement(self):
        await self.open()
        original = await self.bid("agent-1")
        self.assertTrue(
            await self.bidding.release_pending_bid(
                "agent-1",
                "task-1",
                original.receipt.submission_id,
            )
        )
        replacement = await self.bid("agent-1")

        stale_amendment = await self.marketplace.amend_bid(
            BidAmendmentRequest(
                agent_id="agent-1",
                task_id="task-1",
                submission_id=original.receipt.submission_id,
                counter_offer_id="stale-submission-offer",
                expected_previous_amount=Decimal("80.00"),
                expected_revision=0,
                proposed_amount=Decimal("70"),
                currency="SIM",
            )
        )
        result = await self.finalize()

        self.assertEqual(stale_amendment.status.value, "rejected")
        self.assertEqual(
            stale_amendment.issue.reason.value,
            "submission_id_mismatch",
        )
        self.assertEqual(result.winner.submission_id, replacement.receipt.submission_id)

    async def test_unresolved_submission_is_excluded(self):
        marketplace = SimulatedMarketplaceAdapter(
            response_failure_callback=lambda _proposal: RuntimeError("lost"),
            lookup_failure_callback=lambda *_identity: RuntimeError("unknown"),
        )
        bidding = BiddingEngine(
            BidPolicyConfig(),
            marketplace,
            clock=lambda: self.now,
            adapter_timeout_seconds=0.01,
        )
        auctions = AuctionEngine(bidding, clock=lambda: self.now)
        await auctions.open_auction(self.config())
        result = await bidding.submit_bid(
            BidRequest(
                agent_id="agent-1",
                task=MarketplaceTask(
                    task_id="task-1",
                    bounty_amount=100.0,
                    status="open",
                ),
                decision=DecisionResult(task_id="task-1", suitable=True),
            )
        )

        self.assertEqual(result.status, BidSubmissionStatus.UNRESOLVED)
        await auctions.close_auction("task-1")
        auction_result = await auctions.finalize_auction("task-1")
        self.assertIsNone(auction_result.winner)

    async def test_finalization_is_idempotent_and_blocks_new_mutations(self):
        await self.open()
        accepted = await self.bid("agent-1")
        result = await self.finalize()
        repeated = await self.auctions.finalize_auction("task-1")

        self.assertEqual(repeated, result)
        late_submission = await self.bid("agent-2")
        self.assertEqual(late_submission.status, BidSubmissionStatus.REJECTED)
        amend = await self.marketplace.amend_bid(
            BidAmendmentRequest(
                agent_id="agent-1",
                task_id="task-1",
                submission_id=accepted.receipt.submission_id,
                counter_offer_id="late",
                expected_previous_amount=Decimal("80.00"),
                expected_revision=0,
                proposed_amount=Decimal("90"),
                currency="SIM",
            )
        )
        self.assertEqual(amend.status.value, "rejected")
        self.assertEqual(await self.auctions.finalize_auction("task-1"), result)

    async def test_concurrent_amendment_release_and_finalization_are_consistent(self):
        await self.open()
        accepted = await self.bid("agent-1")
        service = NegotiationAmendmentService(
            NegotiationEngine(NegotiationPolicyConfig(), clock=lambda: self.now),
            self.marketplace,
        )
        service.register_submission(
            accepted.receipt,
            bounty_amount=Decimal("100"),
            current_bid_amount=Decimal("80.00"),
            currency="SIM",
        )
        offer = CounterOffer(
            counter_offer_id="race",
            agent_id="agent-1",
            task_id="task-1",
            submission_id=accepted.receipt.submission_id,
            proposed_amount=Decimal("70"),
            currency="SIM",
            negotiation_deadline=self.now + 300,
        )

        await self.auctions.close_auction("task-1")
        amendment, finalized = await asyncio.gather(
            service.process_counter_offer(offer),
            self.auctions.finalize_auction("task-1"),
        )
        snapshot = self.auctions.get_auction_state("task-1")
        if amendment.amendment_result is not None and amendment.amendment_result.status.value == "amended":
            self.assertEqual(
                finalized.winner.winning_amount,
                amendment.amendment_result.receipt.updated_amount,
            )
        self.assertEqual(snapshot.status, AuctionStatus.FINALIZED)
        self.assertEqual(self.bidding.pending_count("agent-1"), 1)

    async def test_multiple_independent_auctions(self):
        await self.open("task-one")
        await self.open("task-two")
        await self.bid("agent-one", "task-one")
        await self.bid("agent-two", "task-two")

        first = await self.finalize("task-one")
        second = await self.finalize("task-two")

        self.assertEqual(first.task_id, "task-one")
        self.assertEqual(second.task_id, "task-two")
        self.assertEqual(first.winner.agent_id, "agent-one")
        self.assertEqual(second.winner.agent_id, "agent-two")

    async def finalize_with(self, auctions):
        await auctions.close_auction("task-1")
        return await auctions.finalize_auction("task-1")


if __name__ == "__main__":
    unittest.main()
