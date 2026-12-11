import tempfile
import unittest
from pathlib import Path

from wp4.event_store import SQLiteEventStore
from wp4.metrics import OutcomeMetrics


class WP4EventStoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_events_survive_store_recreation_and_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.sqlite3"
            first = SQLiteEventStore(path)
            await first.write_event({"event_type": "decision_evaluated", "agent_id": "a", "task_id": "t"})
            await first.write_event({"event_type": "bid_submission_outcome", "agent_id": "a", "task_id": "t", "status": "submitted"})
            await first.write_event({"event_type": "execution_job_failed", "agent_id": "b", "task_id": "u"})
            second = SQLiteEventStore(path)
            events = await second.list_events(agent_id="a")
            self.assertEqual(len(events), 2)
            self.assertEqual(await second.count_events(), 3)

    async def test_metrics_use_recorded_denominators(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteEventStore(Path(directory) / "events.sqlite3")
            await store.write_event({"event_type": "bid_submission_outcome", "status": "submitted"})
            await store.write_event({"event_type": "bid_submission_outcome", "status": "rejected"})
            await store.write_event({"event_type": "execution_job_completed", "task_id": "t"})
            metrics = await OutcomeMetrics(store).snapshot()
            self.assertEqual(metrics["bids"]["submission_rate"], 0.5)
            self.assertEqual(metrics["execution"]["completion_rate"], 1.0)
            self.assertIsNone(metrics["verification"]["verification_rate"])


if __name__ == "__main__":
    unittest.main()
