"""SettlementWatcher: collect payment once the creator marks a task complete.

Stream B, manual B6. Team 3A's settleTask is permissionless and pays the
accepted worker 81% of the escrowed amount (9% stakers, 10% treasury; with
no stakers the 9% goes to the treasury). A second call reverts, so this is
safe to retry. Our agent's own wallet sends it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from chain.client import TeamAChainClient
from chain.errors import ChainError, ChainRevertError
from interfaces.market_index import MarketIndexReader

logger = logging.getLogger("team3c.execution.settlement")

BLOCKED_NOTE_SECONDS = 600


class SettlementWatcher:
    def __init__(
        self,
        *,
        client: TeamAChainClient,
        index: MarketIndexReader,
        wallets,
        agent_ids: list[str],
        event_store,
        clock=time.time,
    ) -> None:
        self.client = client
        self.index = index
        self.wallets = wallets
        self.agent_ids = list(agent_ids)
        self.event_store = event_store
        self._clock = clock
        self._blocked_at: dict[str, float] = {}
        self._submitted: set[str] = set()

    async def _event(self, event_type: str, agent_id: str, task_id: str, **fields: Any) -> None:
        await self.event_store.write_event({
            "event_type": event_type, "agent_id": agent_id, "task_id": task_id, **fields,
        })

    async def check_once(self) -> int:
        by_address = {
            self.wallets.wallet_for(agent_id).address.lower(): agent_id
            for agent_id in self.agent_ids
        }
        settled = 0
        for task in await self.index.list_tasks(status="Completed", limit=500):
            agent_id = by_address.get((task.worker or "").lower())
            if agent_id is None or task.settlement is not None:
                continue
            if task.task_id in self._submitted:
                continue
            try:
                chain_task = await self.client.aio.get_task(task.task_id)
                if chain_task is None or chain_task.status != "Completed":
                    continue
                wallet = self.wallets.wallet_for(agent_id)
                result = await self.client.aio.settle_task(wallet, task.task_id)
            except ChainRevertError as exc:
                if exc.error_name == "TaskNotCompleted":
                    continue  # already settled by someone else
                if exc.error_name == "InsufficientFunds":
                    last = self._blocked_at.get(task.task_id, 0.0)
                    if self._clock() - last >= BLOCKED_NOTE_SECONDS:
                        self._blocked_at[task.task_id] = self._clock()
                        await self._event(
                            "settlement_blocked", agent_id, task.task_id,
                            reason="escrow is below the bounty (creator must deposit)",
                            environment="galileo",
                        )
                    continue
                logger.warning("settleTask %s refused: %s", task.task_id, exc)
                continue
            except ChainError as exc:
                logger.warning("settleTask %s: chain problem, will retry: %s", task.task_id, exc)
                continue
            self._submitted.add(task.task_id)
            event = result.first("TaskSettled")
            args = event.args if event is not None else {}
            await self._event(
                "settlement_submitted", agent_id, task.task_id,
                tx_hash=result.tx_hash, block_number=result.block_number,
                worker=args.get("worker"),
                worker_amount_units=str(args.get("workerAmount", "")),
                staker_amount_units=str(args.get("stakerAmount", "")),
                treasury_amount_units=str(args.get("treasuryAmount", "")),
                environment="galileo",
            )
            settled += 1
        return settled

    async def run_forever(self, interval_seconds: float = 5.0,
                          stop_event: asyncio.Event | None = None) -> None:
        stop_event = stop_event or asyncio.Event()
        while not stop_event.is_set():
            try:
                await self.check_once()
            except Exception:
                logger.exception("settlement watcher round failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                pass
