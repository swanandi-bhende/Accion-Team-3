"""Runtime-facing adapter for the stateful Bidding Engine."""

from __future__ import annotations

from interfaces.bid_manager import BidManager

from .engine import BiddingEngine
from .models import BidRequest, BidSubmissionResult


class BiddingEngineBidManager(BidManager):
    """Adapt the runtime contract to the Phase 3A Bidding Engine API."""

    def __init__(self, engine: BiddingEngine) -> None:
        self.engine = engine

    async def submit_decision(self, request: BidRequest) -> BidSubmissionResult:
        return await self.engine.submit_bid(request)

    async def reconcile_unresolved(
        self,
        agent_id: str,
        task_id: str,
    ) -> BidSubmissionResult:
        return await self.engine.reconcile_unresolved(agent_id, task_id)
