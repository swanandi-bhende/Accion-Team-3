"""Deterministic end-to-end demonstration of the simulated WP3 lifecycle."""

from __future__ import annotations

import asyncio
from decimal import Decimal

from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask

from .auction import AuctionEngine
from .engine import BiddingEngine
from .models import (
    AuctionConfig,
    AuctionSettlementStatus,
    BidPolicyConfig,
    BidRequest,
    BidSubmissionStatus,
    CounterOffer,
    NegotiationPolicyConfig,
)
from .negotiation import NegotiationEngine
from .negotiation_service import NegotiationAmendmentService
from .settlement import AuctionSettlementService
from .simulated_marketplace import SimulatedMarketplaceAdapter


async def run_demo() -> None:
    """Run one reproducible in-memory lifecycle using simulation-only data."""
    now = 1_800_000_000
    task = MarketplaceTask(
        task_id="demo-task-001",
        creator="demo-requester",
        description=(
            "Prepare a concise market research summary from public information."
        ),
        required_capabilities=["research", "writing"],
        deadline=now + 3_600,
        bounty_amount=100.0,
        status="open",
        market_context={"environment": "simulation"},
    )
    marketplace = SimulatedMarketplaceAdapter(clock=lambda: now)
    bidding_engine = BiddingEngine(
        BidPolicyConfig(
            bid_ratio=Decimal("0.80"),
            min_bid_ratio=Decimal("0.50"),
            max_bid_ratio=Decimal("0.95"),
            currency="SIM",
            max_pending_bids_per_agent=2,
        ),
        marketplace,
        clock=lambda: now,
    )
    auction_engine = AuctionEngine(
        bidding_engine,
        clock=lambda: now,
    )
    auction_config = AuctionConfig(
        task_id=task.task_id,
        bounty_amount=Decimal("100"),
        currency="SIM",
        deadline=now + 300,
    )
    await auction_engine.open_auction(auction_config)

    accepted = {}
    for agent_id in ("agent-alpha", "agent-bravo", "agent-charlie"):
        decision = DecisionResult(
            task_id=task.task_id,
            suitable=True,
            match_score=0.95,
            model_suitable=True,
            reasoning="Deterministic WP2-compatible approved decision.",
        )
        result = await bidding_engine.submit_bid(
            BidRequest(
                agent_id=agent_id,
                task=task,
                decision=decision,
            )
        )
        if result.status != BidSubmissionStatus.SUBMITTED or result.receipt is None:
            raise RuntimeError(
                f"Expected confirmed simulated bid for {agent_id}: {result.status}"
            )
        accepted[agent_id] = result.receipt

    print("Environment: simulation | Currency: SIM")
    print("Initial accepted bids:")
    for agent_id, receipt in accepted.items():
        proposal = next(
            proposal
            for proposal in marketplace.accepted_proposals
            if proposal.proposal_id == receipt.proposal_id
        )
        print(
            f"  {agent_id}: {proposal.bid_amount} SIM "
            f"(submission {receipt.submission_id})"
        )

    negotiation_engine = NegotiationEngine(
        NegotiationPolicyConfig(
            currency="SIM",
            min_acceptable_bid_ratio=Decimal("0.50"),
            max_acceptable_bid_ratio=Decimal("0.95"),
            max_negotiation_rounds=2,
        ),
        clock=lambda: now,
    )
    negotiation_service = NegotiationAmendmentService(
        negotiation_engine,
        marketplace,
    )
    negotiated_agent = "agent-charlie"
    negotiated_receipt = accepted[negotiated_agent]
    original_amount = marketplace.active_bid_amount(
        negotiated_agent,
        task.task_id,
        negotiated_receipt.submission_id,
    )
    if original_amount is None:
        raise RuntimeError("Accepted submission is not active in the simulator.")
    negotiation_service.register_submission(
        negotiated_receipt,
        bounty_amount=Decimal("100"),
        current_bid_amount=original_amount,
        currency="SIM",
        task_deadline=task.deadline,
    )
    amendment = await negotiation_service.process_counter_offer(
        CounterOffer(
            counter_offer_id="demo-counter-charlie-001",
            agent_id=negotiated_agent,
            task_id=task.task_id,
            submission_id=negotiated_receipt.submission_id,
            proposed_amount=Decimal("60"),
            currency="SIM",
            negotiation_deadline=now + 180,
        )
    )
    if (
        amendment.amendment_result is None
        or amendment.amendment_result.status.value != "amended"
        or amendment.amendment_result.receipt is None
    ):
        raise RuntimeError("Counter-offer was not confirmed as amended.")
    print(
        f"Negotiated amendment: {negotiated_agent} "
        f"{original_amount} -> "
        f"{amendment.amendment_result.receipt.updated_amount} SIM"
    )

    participants = await auction_engine.collect_bids(task.task_id)
    print(
        "Eligible auction bids: "
        + ", ".join(
            f"{participant.agent_id}={participant.bid_amount} SIM"
            for participant in participants
        )
    )
    await auction_engine.close_auction(task.task_id)
    finalized_result = await auction_engine.finalize_auction(task.task_id)
    if finalized_result.winner is None:
        raise RuntimeError("Expected the auction to select a winner.")
    print(
        f"Winner: {finalized_result.winner.agent_id} "
        f"at {finalized_result.winner.winning_amount} SIM"
    )

    settlement_service = AuctionSettlementService(
        auction_engine,
        bidding_engine,
        negotiation=negotiation_service,
    )
    settlement = await settlement_service.settle(task.task_id)
    if settlement.status != AuctionSettlementStatus.SETTLED:
        raise RuntimeError(
            f"Auction settlement did not complete: {settlement.status}"
        )
    remaining = {
        agent_id: bidding_engine.pending_count(agent_id)
        for agent_id in accepted
    }
    if any(remaining.values()):
        raise RuntimeError(f"Pending slots remain after settlement: {remaining}")
    unchanged = (
        await auction_engine.finalize_auction(task.task_id)
    ) == finalized_result
    if not unchanged:
        raise RuntimeError("Settlement changed the finalized auction result.")
    print(f"Settlement: {settlement.status.value}")
    print(
        "Pending slots after settlement: "
        + ", ".join(f"{agent_id}={count}" for agent_id, count in remaining.items())
    )
    print(f"Historical auction result unchanged: {unchanged}")


def main() -> None:
    asyncio.run(run_demo())


if __name__ == "__main__":
    main()
