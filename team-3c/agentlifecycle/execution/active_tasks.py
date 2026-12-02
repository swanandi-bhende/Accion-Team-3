"""Real awarded-task count per agent, for WP2's capacity rule (manual B7)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from interfaces.market_index import MarketIndexReader


def make_active_task_counter(
    index: MarketIndexReader, wallets
) -> Callable[[str], Awaitable[int]]:
    """async agent_id -> number of InProgress tasks whose worker is its wallet."""

    async def count(agent_id: str) -> int:
        address = wallets.wallet_for(agent_id).address.lower()
        tasks = await index.list_tasks(status="InProgress", limit=1000)
        return sum(1 for task in tasks if (task.worker or "").lower() == address)

    return count
