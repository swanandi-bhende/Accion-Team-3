"""LiveTaskFeed: Open Team 3A tasks + Team 3C task details -> MarketplaceTask.

Implements the WP1 ``TaskMarketplaceService`` (Stream A, manual A2).

- Only Open tasks (Team 3A rule: bids are accepted while Open).
- The description comes from Team 3C's details store and is only used when
  its sha256 equals the on-chain descriptionHash (checked by the store). A
  tampered row is skipped; a task without details gets description=None, so
  WP2 rejects it honestly as requirements_unspecified.
- The task's INPUT data is never put into the MarketplaceTask: the LLM sees
  market_context, and input data is private and can be large.
"""

from __future__ import annotations

import logging

from chain.client import TeamAChainClient
from decision_engine.models.task import MarketplaceTask
from interfaces.market_index import MarketIndexReader
from interfaces.marketplace import TaskMarketplaceService
from market.metadata import SQLiteTaskDetailsStore

logger = logging.getLogger("team3c.market.live_feed")


class LiveTaskFeed(TaskMarketplaceService):
    def __init__(
        self,
        index: MarketIndexReader,
        details_store: SQLiteTaskDetailsStore,
        client: TeamAChainClient,
        *,
        max_tasks: int = 200,
    ) -> None:
        self.index = index
        self.details_store = details_store
        self.client = client
        self.max_tasks = max_tasks

    async def get_available_tasks(self, agent_id: str) -> list[MarketplaceTask]:
        tasks = await self.index.list_tasks(status="Open", limit=self.max_tasks)
        available: list[MarketplaceTask] = []
        for task in tasks:
            try:
                details = await self.details_store.get_details(task.description_hash)
            except ValueError:
                logger.warning(
                    "task details do not match the on-chain hash; task skipped",
                    extra={"task_id": task.task_id},
                )
                continue
            available.append(
                MarketplaceTask(
                    task_id=task.task_id,
                    creator=task.creator,
                    description_hash=task.description_hash,
                    description=details.description if details else None,
                    deadline=task.deadline,
                    bounty_amount=float(self.client.from_units(task.bounty_units)),
                    status="open",
                    funding_status="funded" if task.fully_funded else "unfunded",
                    market_context={
                        "environment": "galileo",
                        "chain_id": self.client.settings.chain_id,
                        "title": details.title if details else None,
                        "bounty_units": str(task.bounty_units),
                        "funded_units": str(task.funded_units),
                        "currency": self.client.settings.token_symbol,
                        "input_type": (
                            details.input.type if details and details.input else None
                        ),
                    },
                )
            )
        return available
