"""AwardWatcher: when Team 3A's BidAccepted names our agent, do the work.

Stream B, manual B5. For each award to one of our wallets:
1. skip work already finished (WP4 execution ledger);
2. confirm ON CHAIN (not only the index) that the task is InProgress and
   that taskWorker == this agent's wallet;
3. wait until escrow >= bounty (Team 3A HANDOFF section 6 funding rule);
4. claim the task in the ledger (one worker loop per task);
5. read the task details + the capabilities the agent's own decision found;
6. run the agent's real handlers (LocalCapabilityExecutor);
7. anchor the result hash on chain with recordArtifact.
Every step writes an event. Nothing is reported as done unless it happened.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from chain.client import TeamAChainClient
from chain.errors import ChainError
from interfaces.market_index import MarketIndexReader
from interfaces.task_executor import TaskExecutor
from market.metadata import SQLiteTaskDetailsStore

logger = logging.getLogger("team3c.execution.awards")

FINISHED = {"completed", "execution_failed"}


class AwardWatcher:
    def __init__(
        self,
        *,
        client: TeamAChainClient,
        index: MarketIndexReader,
        wallets,
        agent_ids: list[str],
        event_store,
        details_store: SQLiteTaskDetailsStore,
        executor: TaskExecutor,
    ) -> None:
        self.client = client
        self.index = index
        self.wallets = wallets
        self.agent_ids = list(agent_ids)
        self.event_store = event_store
        self.details_store = details_store
        self.executor = executor
        self._running: set[str] = set()
        self._funding_noted: set[str] = set()

    def _agent_by_address(self) -> dict[str, str]:
        return {
            self.wallets.wallet_for(agent_id).address.lower(): agent_id
            for agent_id in self.agent_ids
        }

    async def _event(self, event_type: str, agent_id: str, task_id: str, **fields: Any) -> None:
        await self.event_store.write_event({
            "event_type": event_type, "agent_id": agent_id, "task_id": task_id, **fields,
        })

    async def check_once(self) -> int:
        """Handle every pending award once. Returns tasks worked on."""
        by_address = self._agent_by_address()
        worked = 0
        for award in await self.index.awards_for(list(by_address)):
            agent_id = by_address.get(award.worker.lower())
            if agent_id is None or award.task_id in self._running:
                continue
            try:
                if await self._handle(agent_id, award.task_id):
                    worked += 1
            except ChainError as exc:
                logger.warning("award %s: chain problem, will retry: %s", award.task_id, exc)
        return worked

    async def _handle(self, agent_id: str, task_id: str) -> bool:
        wallet = self.wallets.wallet_for(agent_id)
        ledger = await self.event_store.get_execution(task_id)
        status = (ledger or {}).get("status")
        if status in FINISHED:
            return False
        if status == "artifact_pending":
            await self._record_artifact(agent_id, task_id, ledger["detail"]["result_hash"])
            return True
        interrupted = status == "dispatching" and (ledger or {}).get("agent_id") == agent_id

        task = await self.client.aio.get_task(task_id)
        if task is None or task.status != "InProgress":
            return False
        worker = await self.client.aio.task_worker(task_id)
        if worker is None or worker.lower() != wallet.address.lower():
            return False
        escrow = await self.client.aio.escrow_balance(task_id)
        if escrow < task.bounty_units:
            if task_id not in self._funding_noted:
                self._funding_noted.add(task_id)
                await self._event(
                    "execution_waiting_for_funding", agent_id, task_id,
                    escrow_units=str(escrow), bounty_units=str(task.bounty_units),
                    environment="galileo",
                )
            return False

        if not interrupted:
            if not await self.event_store.claim_execution(task_id, agent_id):
                return False
            await self._event("award_received", agent_id, task_id,
                              worker=wallet.address, environment="galileo")

        self._running.add(task_id)
        try:
            await self._event("execution_started", agent_id, task_id,
                              resumed=interrupted, environment="local")
            details = await self.details_store.get_details(task.description_hash)
            required = await self._required_capabilities(agent_id, task_id)
            if details is None:
                return await self._fail(agent_id, task_id, "task details not found")
            if not required:
                return await self._fail(agent_id, task_id, "no recorded decision for this task")
            outcome = await self.executor.execute(
                agent_id=agent_id, worker_address=wallet.address, task_id=task_id,
                required_capabilities=required, details=details,
            )
            if outcome.status != "succeeded":
                return await self._fail(agent_id, task_id, outcome.error or "failed",
                                        capabilities=outcome.capabilities)
            await self.event_store.update_execution(
                task_id, status="artifact_pending", agent_id=agent_id,
                detail={"result_hash": outcome.result_hash,
                        "capabilities": outcome.capabilities},
            )
            await self._record_artifact(agent_id, task_id, outcome.result_hash,
                                        capabilities=outcome.capabilities)
            return True
        finally:
            self._running.discard(task_id)

    async def _required_capabilities(self, agent_id: str, task_id: str) -> list[str]:
        events = await self.event_store.list_events(
            agent_id=agent_id, task_id=task_id, event_type="decision_evaluated", limit=100,
        )
        for event in reversed(events):
            decision = event.get("decision") or {}
            if decision.get("suitable"):
                return list(decision.get("required_capabilities") or [])
        return []

    async def _fail(self, agent_id: str, task_id: str, error: str, **fields: Any) -> bool:
        await self._event("execution_failed", agent_id, task_id, error=error,
                          environment="local", **fields)
        await self.event_store.update_execution(
            task_id, status="execution_failed", agent_id=agent_id, detail={"error": error},
        )
        return True

    async def _record_artifact(self, agent_id: str, task_id: str, result_hash: str,
                               capabilities: list[str] | None = None) -> None:
        wallet = self.wallets.wallet_for(agent_id)
        try:
            tx = await self.client.aio.record_artifact(wallet, task_id, result_hash)
        except ChainError as exc:
            logger.warning("recordArtifact for %s failed, will retry: %s", task_id, exc)
            return
        await self._event("execution_succeeded", agent_id, task_id,
                          result_hash=result_hash, capabilities=capabilities or [],
                          environment="local")
        await self._event("artifact_recorded", agent_id, task_id,
                          result_hash=result_hash, tx_hash=tx.tx_hash,
                          block_number=tx.block_number, environment="galileo")
        await self.event_store.update_execution(
            task_id, status="completed", agent_id=agent_id,
            detail={"result_hash": result_hash, "artifact_tx": tx.tx_hash},
        )

    async def run_forever(self, interval_seconds: float = 5.0,
                          stop_event: asyncio.Event | None = None) -> None:
        stop_event = stop_event or asyncio.Event()
        while not stop_event.is_set():
            try:
                await self.check_once()
            except Exception:
                logger.exception("award watcher round failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                pass
