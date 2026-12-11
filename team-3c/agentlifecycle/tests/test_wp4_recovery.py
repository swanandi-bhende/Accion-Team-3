import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from wp4.event_store import SQLiteEventStore
from wp4.orchestration import AcceptedTaskExecutionService


class FakeDispatcher:
    def __init__(self):
        self.calls = 0
        self.resumes = 0

    async def dispatch_with_tracking(self, task, *, on_submitted=None):
        self.calls += 1
        await on_submitted("job-123", "abc123")
        return {"task_id": task.task_id, "job_id": "job-123", "status": "completed",
                "receipt": {"execution": {"input_hash": "abc123"}}}

    async def resume(self, task, job_id, *, input_hash=None):
        self.resumes += 1
        return {"task_id": task.task_id, "job_id": job_id, "status": "completed",
                "receipt": {"execution": {"input_hash": input_hash}}}


class WP4RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_job_id_is_persisted_before_dispatch_finishes(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteEventStore(Path(folder) / "events.sqlite")
            dispatcher = FakeDispatcher()
            service = AcceptedTaskExecutionService(dispatcher, store)
            task = SimpleNamespace(task_id="task-1", status="inprogress")
            result = await service.on_bid_accepted(task, agent_id="agent-1")
            record = await store.get_execution("task-1")
            self.assertEqual(result["status"], "completed")
            self.assertEqual(record["job_id"], "job-123")
            self.assertEqual(record["status"], "completed")
            self.assertEqual(dispatcher.calls, 1)

    async def test_existing_submitted_job_is_resumed_not_redispatched(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteEventStore(Path(folder) / "events.sqlite")
            await store.update_execution("task-2", status="submitted", job_id="job-existing",
                                         detail={"input_hash": "hash-existing"})
            dispatcher = FakeDispatcher()
            service = AcceptedTaskExecutionService(dispatcher, store)
            task = SimpleNamespace(task_id="task-2", status="inprogress")
            result = await service.on_bid_accepted(task)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(dispatcher.resumes, 1)
            self.assertEqual(dispatcher.calls, 0)

    async def test_uncertain_submission_is_not_redispatched(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteEventStore(Path(folder) / "events.sqlite")
            await store.update_execution("task-3", status="submission_uncertain",
                                         detail={"outcome_uncertain": True})
            dispatcher = FakeDispatcher()
            service = AcceptedTaskExecutionService(dispatcher, store)
            result = await service.on_bid_accepted(
                SimpleNamespace(task_id="task-3", status="inprogress"))
            self.assertEqual(result["status"], "reconciliation_required")
            self.assertEqual(dispatcher.calls, 0)

    async def test_only_explicitly_safe_failure_can_be_reclaimed(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteEventStore(Path(folder) / "events.sqlite")
            await store.update_execution("task-4", status="dispatch_failed",
                                         detail={"safe_to_retry": False})
            self.assertFalse(await store.claim_execution("task-4"))
            await store.update_execution("task-5", status="dispatch_failed",
                                         detail={"safe_to_retry": True})
            self.assertTrue(await store.claim_execution("task-5"))


if __name__ == "__main__":
    unittest.main()
