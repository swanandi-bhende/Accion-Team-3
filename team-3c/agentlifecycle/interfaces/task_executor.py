"""FROZEN CONTRACT: doing the awarded work with an agent's real capabilities.

Owner of the real implementation: Stream B (``execution/local_executor.py``,
``LocalCapabilityExecutor``). Caller: Stream B's AwardWatcher, only after
Team 3A's BidAccepted names this agent's wallet as the worker.

Rules:
- Run ONLY capabilities that are in the agent's verified capability_manifest
  and have a registered handler.
- ``required_capabilities`` comes from the agent's own recorded decision
  (the Task Reader's reading of the description), never guessed here.
- On success the result is stored with SQLiteTaskDetailsStore.put_result and
  its content hash is returned, so the caller can anchor it on chain with
  recordArtifact.
- On failure return status "failed" with a short error (no stack traces, no
  task input in the message). Never invent a success.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from market.metadata import TaskDetails


@dataclass(frozen=True)
class ExecutionOutcome:
    status: Literal["succeeded", "failed"]
    capabilities: list[str] = field(default_factory=list)
    result_hash: str | None = None   # 0x + sha256 of the stored TaskResult
    error: str | None = None


class TaskExecutor(Protocol):
    async def execute(
        self,
        *,
        agent_id: str,
        worker_address: str,
        task_id: str,
        required_capabilities: list[str],
        details: TaskDetails,
    ) -> ExecutionOutcome:
        ...
