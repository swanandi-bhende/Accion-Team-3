"""Outcome metrics calculated only from persisted event evidence."""
from __future__ import annotations

from collections import Counter
from typing import Any


# Team 3B job events (wp4/team3b.py) and Team 3C local execution events
# (execution/award_watcher.py) -> one outcome vocabulary.
_EXECUTION_EVENTS = {
    "execution_job_submitted": "execution_job_submitted",
    "execution_started": "execution_job_submitted",
    "execution_job_completed": "execution_job_completed",
    "execution_succeeded": "execution_job_completed",
    "execution_job_failed": "execution_job_failed",
    "execution_failed": "execution_job_failed",
}


class OutcomeMetrics:
    def __init__(self, event_store) -> None:
        self.event_store = event_store

    async def snapshot(self, *, agent_id: str | None = None) -> dict[str, Any]:
        events = await self._load_all_events(agent_id=agent_id)

        counts = Counter(
            str(event.get("event_type", "unknown"))
            for event in events
        )

        bid_status = Counter()
        executions: dict[str, str] = {}
        verified: dict[str, dict[str, bool]] = {}
        decisions = 0

        for event in events:
            kind = event.get("event_type")

            if kind == "decision_evaluated":
                decisions += 1

            elif kind == "bid_submission_outcome":
                bid_status[str(event.get("status", "unknown"))] += 1

            elif kind in _EXECUTION_EVENTS:
                task = str(event.get("task_id", "unknown"))

                # Events are loaded in persisted insertion order.
                # The latest recorded execution event determines the outcome.
                # Team 3B job events and Team 3C local execution events are
                # normalised to the same three outcomes.
                executions[task] = _EXECUTION_EVENTS[str(kind)]

            elif kind == "execution_proof_verified":
                task = str(event.get("task_id", "unknown"))
                proof = str(event.get("proof_format", "unknown"))

                verified.setdefault(task, {})[proof] = bool(
                    event.get("verified")
                )

        submitted = bid_status.get("submitted", 0)
        bid_attempts = sum(bid_status.values())

        completed = sum(
            status == "execution_job_completed"
            for status in executions.values()
        )

        failed = sum(
            status == "execution_job_failed"
            for status in executions.values()
        )

        known_execution_outcomes = completed + failed

        tasks_with_all_recorded_proofs_verified = sum(
            bool(proofs) and all(proofs.values())
            for proofs in verified.values()
        )

        proof_checks = sum(
            len(proofs) for proofs in verified.values()
        )

        successful_checks = sum(
            sum(result is True for result in proofs.values())
            for proofs in verified.values()
        )

        return {
            "source": "persisted_event_history",
            "sample_size": len(events),
            "events_by_type": dict(counts),

            "decisions": {
                "evaluated": decisions,
            },

            "bids": {
                "attempts": bid_attempts,
                "submitted": submitted,
                "submission_rate": _ratio(submitted, bid_attempts),
                "outcomes_by_status": dict(bid_status),
            },

            "execution": {
                "tasks_with_recorded_outcome": known_execution_outcomes,
                "completed": completed,
                "failed": failed,
                "completion_rate": _ratio(
                    completed, known_execution_outcomes
                ),
            },

            "verification": {
                "proof_checks": proof_checks,
                "successful_checks": successful_checks,
                "verification_rate": _ratio(
                    successful_checks, proof_checks
                ),
                "tasks_with_all_recorded_proofs_verified":
                    tasks_with_all_recorded_proofs_verified,
            },

            "note": (
                "Metrics use persisted event evidence only. "
                "Rates are null when their denominator is zero. "
                "Missing outcomes are not counted as failures. "
                "Verification counts cover recorded proofs only, "
                "not proofs that may be expected but were never recorded."
            ),
        }

    async def _load_all_events(
        self, *, agent_id: str | None = None
    ) -> list[dict[str, Any]]:
        events = []
        offset = 0
        page_size = 5000

        while True:
            page = await self.event_store.list_events(
                agent_id=agent_id,
                limit=page_size,
                offset=offset,
            )

            events.extend(page)

            if len(page) < page_size:
                break

            offset += page_size

        return events


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None
