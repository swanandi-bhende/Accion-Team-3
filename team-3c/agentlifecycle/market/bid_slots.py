"""BidSlotReleaser: free WP3 pending-bid slots when a task leaves Open.

Why (manual A4): WP3 limits each agent to 3 pending bids. In simulation the
auction settlement frees them; on Team 3A's real chain nothing "finishes" a
bid, so without this an agent would stop bidding after 3 tasks. Once a task
is no longer Open (someone's bid was accepted, or later states), the bid can
never be accepted any more, so its slot is released.
"""

from __future__ import annotations

from typing import Any

from bidding.engine import BiddingEngine
from interfaces.market_index import MarketIndexReader


class BidSlotReleaser:
    def __init__(
        self,
        bidding_engine: BiddingEngine,
        index: MarketIndexReader,
        history_writer: Any = None,
    ) -> None:
        self.bidding_engine = bidding_engine
        self.index = index
        self.history_writer = history_writer

    async def release_finished(self, agent_ids: list[str]) -> int:
        released = 0
        for agent_id in agent_ids:
            for receipt in self.bidding_engine.pending_bids(agent_id):
                task = await self.index.get_task(receipt.task_id)
                if task is None or task.status == "Open":
                    continue
                ok = await self.bidding_engine.release_pending_bid(
                    agent_id, receipt.task_id, receipt.submission_id
                )
                if not ok:
                    continue
                released += 1
                if self.history_writer is not None:
                    await self.history_writer.write_event({
                        "event_type": "bid_slot_released",
                        "agent_id": agent_id,
                        "task_id": receipt.task_id,
                        "task_status": task.status,
                        "won": bool(task.worker)
                        and receipt.submission_id.endswith(task.worker.lower()),
                        "environment": "galileo",
                    })
        return released
