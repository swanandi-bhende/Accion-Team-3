"""FROZEN CONTRACT: the market index (Team 3A chain data, cached locally).

Owner of the real implementation: Stream A (``market/indexer.py``,
``ChainMarketIndexer``), which reads Team 3A events and fills these records.
Users: Stream A's LiveTaskFeed, Stream B's AwardWatcher/SettlementWatcher,
Stream C's HTTP API. Until Stream A is finished, everyone tests with
``InMemoryMarketIndex`` below (same methods, filled by the test).

Do not change field names or method signatures without telling all streams.
All amounts are integer token units (TEST has 18 decimals). All task IDs are
lowercase "0x" + 64 hex. All addresses are checksummed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Protocol

TASK_STATUSES = ("Open", "InProgress", "Completed", "Settled")


@dataclass(frozen=True)
class IndexedTask:
    task_id: str
    creator: str
    description_hash: str
    deadline: int
    bounty_units: int
    status: str                       # Open | InProgress | Completed | Settled
    created_block: int
    funded_units: int = 0             # sum of TaskFunded amounts
    worker: str | None = None         # set by BidAccepted
    bid_count: int = 0
    artifact_hash: str | None = None  # latest ArtifactRecorded content hash
    settlement: dict[str, Any] | None = None  # TaskSettled args, once settled

    @property
    def fully_funded(self) -> bool:
        """Team 3A rule: funded when the SUM of deposits >= bountyAmount."""
        return self.funded_units >= self.bounty_units > 0


@dataclass(frozen=True)
class IndexedBid:
    task_id: str
    bidder: str
    price_units: int
    eta_seconds: int
    block_number: int
    tx_hash: str


@dataclass(frozen=True)
class IndexedAward:
    """One BidAccepted event."""

    task_id: str
    worker: str
    block_number: int
    event_key: str  # "txhash:logindex" - unique, use it to de-duplicate


class MarketIndexReader(Protocol):
    async def list_tasks(
        self, *, status: str | None = None, limit: int = 100, offset: int = 0
    ) -> list[IndexedTask]:
        """Newest first. ``status`` filters by one of TASK_STATUSES."""
        ...

    async def get_task(self, task_id: str) -> IndexedTask | None:
        ...

    async def list_bids(self, task_id: str) -> list[IndexedBid]:
        """Oldest first."""
        ...

    async def awards_for(self, workers: list[str]) -> list[IndexedAward]:
        """BidAccepted events whose worker is one of ``workers``."""
        ...


class InMemoryMarketIndex:
    """Test double with the MarketIndexReader methods. Tests fill it."""

    def __init__(self) -> None:
        self.tasks: dict[str, IndexedTask] = {}
        self.bids: dict[str, list[IndexedBid]] = {}
        self.awards: list[IndexedAward] = []

    # --- filling (tests only) ---
    def add_task(self, task: IndexedTask) -> None:
        self.tasks[task.task_id] = task

    def update_task(self, task_id: str, **changes: Any) -> IndexedTask:
        self.tasks[task_id] = replace(self.tasks[task_id], **changes)
        return self.tasks[task_id]

    def add_bid(self, bid: IndexedBid) -> None:
        self.bids.setdefault(bid.task_id, []).append(bid)
        task = self.tasks.get(bid.task_id)
        if task is not None:
            self.update_task(bid.task_id, bid_count=len(self.bids[bid.task_id]))

    def add_award(self, award: IndexedAward) -> None:
        self.awards.append(award)
        if award.task_id in self.tasks:
            self.update_task(award.task_id, worker=award.worker, status="InProgress")

    # --- MarketIndexReader ---
    async def list_tasks(self, *, status=None, limit=100, offset=0):
        items = sorted(self.tasks.values(), key=lambda t: -t.created_block)
        if status is not None:
            items = [t for t in items if t.status == status]
        return items[offset: offset + limit]

    async def get_task(self, task_id):
        return self.tasks.get(str(task_id).lower())

    async def list_bids(self, task_id):
        return list(self.bids.get(str(task_id).lower(), []))

    async def awards_for(self, workers):
        wanted = {w.lower() for w in workers}
        return [a for a in self.awards if a.worker.lower() in wanted]


__all__ = [
    "IndexedAward", "IndexedBid", "IndexedTask", "InMemoryMarketIndex",
    "MarketIndexReader", "TASK_STATUSES",
]
