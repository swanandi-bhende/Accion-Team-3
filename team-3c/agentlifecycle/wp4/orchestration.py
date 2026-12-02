"""BidAccepted-triggered execution orchestration with durable job recovery."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class AcceptedTaskExecutionService:
    def __init__(self, dispatcher, event_store) -> None:
        self.dispatcher = dispatcher
        self.event_store = event_store

    async def on_bid_accepted(
        self, task, *, agent_id: str | None = None
    ) -> dict[str, Any]:
        status = str(getattr(task, "status", "")).lower().replace("-", "_")

        if status not in {"inprogress", "in_progress", "accepted"}:
            raise ValueError(
                "BidAccepted execution requires an accepted/in-progress task"
            )

        task_id = str(getattr(task, "task_id", "") or "")
        if not task_id:
            raise ValueError("Accepted task is missing task_id")

        get_execution = getattr(self.event_store, "get_execution", None)
        record = await get_execution(task_id) if callable(get_execution) else None

        # Recover an existing execution instead of submitting another job.
        if record:
            state = str(record["status"]).lower()

            if state in {"completed", "succeeded", "success"}:
                return {
                    "task_id": task_id,
                    "job_id": record.get("job_id"),
                    "status": "already_completed",
                    "execution": record,
                }

            if record.get("job_id"):
                return await self._resume_existing(
                    task=task,
                    task_id=task_id,
                    agent_id=agent_id,
                    record=record,
                )

            if state in {
                "dispatching",
                "submission_uncertain",
                "reconciliation_required",
            }:
                return {
                    "task_id": task_id,
                    "status": "reconciliation_required",
                    "execution": record,
                }

        # The SQLite event store provides an atomic claim.
        claim = getattr(self.event_store, "claim_execution", None)

        if callable(claim):
            claimed = await claim(task_id, agent_id)

            if not claimed:
                latest = await self.event_store.get_execution(task_id)
                return {
                    "task_id": task_id,
                    "status": "already_processing",
                    "execution": latest,
                }
        else:
            # Best-effort fallback only. This check is not atomic.
            prior = await self.event_store.list_events(
                task_id=task_id,
                event_type="execution_dispatch_started",
                limit=1,
            )
            if prior:
                return {
                    "task_id": task_id,
                    "status": "already_dispatched",
                    "event": prior[0],
                }

        await self.event_store.write_event({
            "event_type": "execution_dispatch_started",
            "task_id": task_id,
            "agent_id": agent_id,
            "environment": "team3b",
        })

        try:
            tracked_dispatch = getattr(
                self.dispatcher, "dispatch_with_tracking", None
            )

            if callable(tracked_dispatch):

                async def on_submitted(
                    job_id: str, input_hash: str | None = None
                ) -> None:
                    await self.event_store.update_execution(
                        task_id,
                        status="submitted",
                        job_id=job_id,
                        agent_id=agent_id,
                        detail={"input_hash": input_hash} if input_hash else {},
                    )
                    await self.event_store.write_event({
                        "event_type": "execution_job_submitted",
                        "task_id": task_id,
                        "agent_id": agent_id,
                        "job_id": job_id,
                        "input_hash": input_hash,
                        "environment": "team3b",
                    })

                result = await tracked_dispatch(
                    task, on_submitted=on_submitted
                )
            else:
                result = await self.dispatcher.dispatch(task)

            self._validate_result(result)

        except Exception as exc:
            await self._record_dispatch_error(
                task_id=task_id,
                agent_id=agent_id,
                exc=exc,
            )
            raise

        return await self._record_result(task_id, agent_id, result)

    async def _resume_existing(
        self,
        *,
        task,
        task_id: str,
        agent_id: str | None,
        record: Mapping[str, Any],
    ) -> dict[str, Any]:
        resume = getattr(self.dispatcher, "resume", None)
        job_id = str(record["job_id"])
        detail = record.get("detail") or {}
        input_hash = detail.get("input_hash") if isinstance(detail, Mapping) else None

        if not callable(resume):
            return {
                "task_id": task_id,
                "job_id": job_id,
                "status": "reconciliation_required",
                "execution": record,
            }

        try:
            result = await resume(
                task,
                job_id,
                input_hash=input_hash,
            )
            self._validate_result(result)

        except Exception as exc:
            # Preserve the known job ID. Never turn a known submission into
            # a fresh dispatch just because polling or recovery failed.
            await self.event_store.update_execution(
                task_id,
                status="reconciliation_required",
                job_id=job_id,
                agent_id=agent_id,
                detail={
                    "input_hash": input_hash,
                    "recovery_error_type": type(exc).__name__,
                    "recovery_error": str(exc),
                },
            )
            await self.event_store.write_event({
                "event_type": "execution_recovery_failed",
                "task_id": task_id,
                "agent_id": agent_id,
                "job_id": job_id,
                "environment": "team3b",
                "error_type": type(exc).__name__,
                "message": str(exc),
            })
            raise

        return await self._record_result(task_id, agent_id, result)

    async def _record_dispatch_error(
        self,
        *,
        task_id: str,
        agent_id: str | None,
        exc: Exception,
    ) -> None:
        uncertain = bool(getattr(exc, "outcome_uncertain", False))
        safe_to_retry = (
            bool(getattr(exc, "safe_to_retry", False)) and not uncertain
        )

        # A job ID already recorded by on_submitted is valuable recovery
        # information. Preserve it if polling fails after submission.
        existing = await self.event_store.get_execution(task_id)
        existing_job_id = existing.get("job_id") if existing else None
        existing_detail = (
            existing.get("detail", {}) if existing else {}
        )
        existing_input_hash = (
            existing_detail.get("input_hash")
            if isinstance(existing_detail, Mapping)
            else None
        )

        if existing_job_id:
            execution_status = "reconciliation_required"
            safe_to_retry = False
        else:
            execution_status = (
                "submission_uncertain" if uncertain else "dispatch_failed"
            )

        detail = {
            "error_type": type(exc).__name__,
            "message": str(exc),
            "safe_to_retry": safe_to_retry,
            "outcome_uncertain": uncertain,
        }
        if existing_input_hash:
            detail["input_hash"] = existing_input_hash

        await self.event_store.update_execution(
            task_id,
            status=execution_status,
            job_id=existing_job_id,
            agent_id=agent_id,
            detail=detail,
        )

        await self.event_store.write_event({
            "event_type": (
                "execution_dispatch_uncertain"
                if uncertain
                else "execution_dispatch_failed"
            ),
            "task_id": task_id,
            "agent_id": agent_id,
            "job_id": existing_job_id,
            "environment": "team3b",
            "error_type": type(exc).__name__,
            "message": str(exc),
            "safe_to_retry": safe_to_retry,
        })

    @staticmethod
    def _validate_result(result: Any) -> None:
        if not isinstance(result, Mapping):
            raise TypeError(
                "Execution dispatcher must return a mapping"
            )

    async def _record_result(
        self,
        task_id: str,
        agent_id: str | None,
        result: Mapping[str, Any],
    ) -> dict[str, Any]:
        self._validate_result(result)

        job_id = result.get("job_id")
        result_status = str(result.get("status") or "unknown").lower()

        await self.event_store.update_execution(
            task_id,
            status=result_status,
            job_id=str(job_id) if job_id else None,
            agent_id=agent_id,
            detail=dict(result),
        )

        await self.event_store.write_event({
            "event_type": "execution_dispatch_result",
            "task_id": task_id,
            "agent_id": agent_id,
            "environment": "team3b",
            "job_id": job_id,
            "status": result_status,
        })

        return dict(result)
