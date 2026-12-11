"""LocalCapabilityExecutor: do awarded work with the agent's real handlers.

Implements interfaces.task_executor.TaskExecutor (Stream B, manual B4).
Runs only capabilities that are in the agent's manifest AND have a
registered handler, on the task's input, in the order the agent's own
decision recorded them. Never invents a success.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping

from interfaces.task_executor import ExecutionOutcome
from market.metadata import SQLiteTaskDetailsStore, TaskDetails, TaskResult


class LocalCapabilityExecutor:
    def __init__(
        self,
        capability_registry,
        details_store: SQLiteTaskDetailsStore,
        manifests: Mapping[str, list[str]],
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.capability_registry = capability_registry
        self.details_store = details_store
        self.manifests = {k: list(v) for k, v in manifests.items()}
        self._clock = clock

    async def execute(
        self,
        *,
        agent_id: str,
        worker_address: str,
        task_id: str,
        required_capabilities: list[str],
        details: TaskDetails,
    ) -> ExecutionOutcome:
        capabilities = list(dict.fromkeys(required_capabilities or []))
        if not capabilities:
            return ExecutionOutcome("failed", error="no required capabilities recorded")
        manifest = self.manifests.get(agent_id, [])
        for capability in capabilities:
            if capability not in manifest:
                return ExecutionOutcome(
                    "failed", capabilities,
                    error=f"{capability} is not in {agent_id}'s capability manifest",
                )
            if not await self.capability_registry.is_capability_available(capability):
                return ExecutionOutcome(
                    "failed", capabilities, error=f"no handler registered for {capability}"
                )
        if details.input is None:
            return ExecutionOutcome("failed", capabilities, error="task has no input")

        outputs: dict[str, object] = {}
        for capability in capabilities:
            try:
                outputs[capability] = await self.capability_registry.invoke_capability(
                    capability, details.input.content
                )
            except Exception as exc:  # report, never hide
                return ExecutionOutcome(
                    "failed", capabilities,
                    error=f"{capability}: {type(exc).__name__}: {str(exc)[:200]}",
                )

        result = TaskResult(
            task_id=task_id,
            agent_id=agent_id,
            worker_address=worker_address,
            capabilities=capabilities,
            outputs=outputs,
            produced_at=float(self._clock()),
        )
        result_hash = await self.details_store.put_result(result)
        return ExecutionOutcome("succeeded", capabilities, result_hash=result_hash)
