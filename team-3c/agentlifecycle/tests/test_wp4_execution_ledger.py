from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wp4.event_store import SQLiteEventStore


class WP4ExecutionLedgerTests(unittest.IsolatedAsyncioTestCase):
    async def test_execution_ledger_survives_reopening(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "events.sqlite3"
            first = SQLiteEventStore(database)
            self.assertTrue(await first.claim_execution("task-1", "agent-1"))
            await first.update_execution(
                "task-1", status="submitted", job_id="job-1",
                agent_id="agent-1", detail={"status": "submitted"},
            )
            second = SQLiteEventStore(database)
            record = await second.get_execution("task-1")
            self.assertEqual(record["status"], "submitted")
            self.assertEqual(record["job_id"], "job-1")
            self.assertFalse(await second.claim_execution("task-1", "agent-1"))

    async def test_memory_database_is_usable(self):
        store = SQLiteEventStore(":memory:")
        await store.write_event({"event_type": "test", "task_id": "task-2"})
        self.assertEqual(await store.count_events(), 1)
        self.assertTrue(await store.claim_execution("task-2"))
