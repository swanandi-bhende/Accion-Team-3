"""End-to-end tests for the standalone simulated WP3 lifecycle."""

import time
import unittest
from decimal import Decimal

from bidding.auction import AuctionEngine
from bidding.engine import BiddingEngine
from bidding.models import (
    AuctionConfig,
    AuctionSettlementStatus,
    BidPolicyConfig,
    BidRequest,
    BidSubmissionStatus,
    CounterOffer,
    NegotiationPolicyConfig,
)
from bidding.negotiation import NegotiationEngine
from bidding.negotiation_service import NegotiationAmendmentService
from bidding.runtime_adapter import BiddingEngineBidManager
from bidding.settlement import AuctionSettlementService
from bidding.simulated_marketplace import SimulatedMarketplaceAdapter
from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask
from interfaces.bid_manager import BidManager


class Wp3EndToEndTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = int(time.time())
        self.task = MarketplaceTask(
            task_id="e2e-task",
            creator="requester",
            description="Research and summarize public market information.",
            required_capabilities=["research", "writing"],
            deadline=self.now + 600,
            bounty_amount=100.0,
            status="open",
            market_context={"environment": "simulation"},
        )
        self.marketplace = SimulatedMarketplaceAdapter(clock=lambda: self.now)
        self.engine = BiddingEngine(
            BidPolicyConfig(
                bid_ratio=Decimal("0.80"),
                min_bid_ratio=Decimal("0.50"),
                max_bid_ratio=Decimal("0.95"),
                currency="SIM",
                max_pending_bids_per_agent=2,
            ),
            self.marketplace,
            clock=lambda: self.now,
        )
        self.auctions = AuctionEngine(self.engine, clock=lambda: self.now)
        self.config = AuctionConfig(
            task_id=self.task.task_id,
            bounty_amount=Decimal("100"),
            currency="SIM",
            deadline=self.now + 300,
        )
        await self.auctions.open_auction(self.config)

    def request(self, agent_id, *, suitable=True):
        decision = DecisionResult(
            task_id=self.task.task_id,
            suitable=suitable,
            match_score=0.9 if suitable else 0.1,
            model_suitable=suitable,
            reasoning="WP2-compatible test decision",
        )
        return BidRequest(
            agent_id=agent_id,
            task=self.task,
            decision=decision,
        )

    async def test_complete_lifecycle_negotiation_auction_and_settlement(self):
        accepted = {}
        for agent_id in ("agent-a", "agent-b", "agent-c"):
            result = await self.engine.submit_bid(self.request(agent_id))
            self.assertEqual(result.status, BidSubmissionStatus.SUBMITTED)
            self.assertIsNotNone(result.receipt)
            accepted[agent_id] = result.receipt

        initial_amounts = {
            agent_id: self.marketplace.active_bid_amount(
                agent_id,
                self.task.task_id,
                receipt.submission_id,
            )
            for agent_id, receipt in accepted.items()
        }
        self.assertEqual(
            set(initial_amounts.values()),
            {Decimal("80.00")},
        )

        negotiation = NegotiationEngine(
            NegotiationPolicyConfig(
                currency="SIM",
                min_acceptable_bid_ratio=Decimal("0.50"),
                max_acceptable_bid_ratio=Decimal("0.95"),
                max_negotiation_rounds=2,
            ),
            clock=lambda: self.now,
        )
        amendment_service = NegotiationAmendmentService(
            negotiation,
            self.marketplace,
        )
        selected_receipt = accepted["agent-c"]
        amendment_service.register_submission(
            selected_receipt,
            bounty_amount=Decimal("100"),
            current_bid_amount=initial_amounts["agent-c"],
            currency="SIM",
            task_deadline=self.task.deadline,
        )
        amendment = await amendment_service.process_counter_offer(
            CounterOffer(
                counter_offer_id="e2e-offer-agent-c",
                agent_id="agent-c",
                task_id=self.task.task_id,
                submission_id=selected_receipt.submission_id,
                proposed_amount=Decimal("60"),
                currency="SIM",
                negotiation_deadline=self.now + 120,
            )
        )
        self.assertEqual(amendment.amendment_result.status.value, "amended")
        self.assertEqual(
            self.marketplace.active_bid_amount(
                "agent-c",
                self.task.task_id,
                selected_receipt.submission_id,
            ),
            Decimal("60.00"),
        )

        participants = await self.auctions.collect_bids(self.task.task_id)
        self.assertEqual(len(participants), 3)
        await self.auctions.close_auction(self.task.task_id)
        auction_result = await self.auctions.finalize_auction(
            self.task.task_id
        )
        self.assertEqual(auction_result.winner.agent_id, "agent-c")
        self.assertEqual(
            auction_result.winner.winning_amount,
            Decimal("60.00"),
        )

        settlement = AuctionSettlementService(
            self.auctions,
            self.engine,
            negotiation=amendment_service,
        )
        result = await settlement.settle(self.task.task_id)

        self.assertEqual(result.status, AuctionSettlementStatus.SETTLED)
        self.assertTrue(
            all(
                self.engine.pending_count(agent_id) == 0
                for agent_id in accepted
            )
        )
        self.assertEqual(
            await self.auctions.finalize_auction(self.task.task_id),
            auction_result,
        )
        self.assertEqual(result.settlement.auction_result, auction_result)

    async def test_no_valid_bids_settles_without_pending_slot_leaks(self):
        rejected = await self.engine.submit_bid(
            self.request("agent-no-bid", suitable=False)
        )
        self.assertEqual(rejected.status, BidSubmissionStatus.REJECTED)

        await self.auctions.close_auction(self.task.task_id)
        auction_result = await self.auctions.finalize_auction(
            self.task.task_id
        )
        self.assertIsNone(auction_result.winner)

        settlement = AuctionSettlementService(self.auctions, self.engine)
        result = await settlement.settle(self.task.task_id)
        self.assertEqual(result.status, AuctionSettlementStatus.SETTLED)
        self.assertEqual(self.engine.pending_count("agent-no-bid"), 0)

    async def test_settlement_is_idempotent_and_does_not_change_history(self):
        accepted = await self.engine.submit_bid(self.request("agent-a"))
        await self.auctions.close_auction(self.task.task_id)
        auction_result = await self.auctions.finalize_auction(
            self.task.task_id
        )
        settlement = AuctionSettlementService(self.auctions, self.engine)

        first = await settlement.settle(self.task.task_id)
        second = await settlement.settle(self.task.task_id)

        self.assertEqual(first, second)
        self.assertEqual(self.engine.pending_count("agent-a"), 0)
        self.assertEqual(
            first.settlement.participants[0].submission_id,
            accepted.receipt.submission_id,
        )
        self.assertEqual(first.settlement.auction_result, auction_result)
        self.assertEqual(
            self.auctions.get_auction_state(self.task.task_id).result,
            auction_result,
        )

    async def test_runtime_bid_manager_adapter_uses_same_submission_contract(self):
        adapter = BiddingEngineBidManager(self.engine)
        self.assertIsInstance(adapter, BidManager)

        result = await adapter.submit_decision(self.request("runtime-agent"))

        self.assertEqual(result.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(result.receipt.agent_id, "runtime-agent")
        self.assertEqual(result.receipt.task_id, self.task.task_id)
        self.assertEqual(self.engine.pending_count("runtime-agent"), 1)


if __name__ == "__main__":
    unittest.main()
