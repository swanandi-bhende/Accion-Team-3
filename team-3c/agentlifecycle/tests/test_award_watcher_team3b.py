import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from execution.award_watcher import AwardWatcher
from market.metadata import SQLiteTaskDetailsStore, TaskDetails, TaskInput
from wp4.event_store import SQLiteEventStore


class _FakeWallet:
    def __init__(self, address: str) -> None:
        self.address = address
        self.wallet_address = address


class _FakeWalletManager:
    def __init__(self, address: str) -> None:
        self._wallet = _FakeWallet(address)

    def wallet_for(self, _agent_id: str) -> _FakeWallet:
        return self._wallet


class _FakeAsyncChain:
    def __init__(self, worker: str, description_hash: str) -> None:
        self._worker = worker
        self._description_hash = description_hash
        self.recorded_artifacts: list[tuple[str, str]] = []

    async def get_task(self, _task_id: str):
        return SimpleNamespace(
            status="InProgress",
            bounty_units=100,
            description_hash=self._description_hash,
        )

    async def task_worker(self, _task_id: str) -> str:
        return self._worker

    async def escrow_balance(self, _task_id: str) -> int:
        return 100

    async def record_artifact(self, _wallet, task_id: str, result_hash: str):
        self.recorded_artifacts.append((task_id, result_hash))
        return SimpleNamespace(tx_hash="0x" + "11" * 32, block_number=42)


class _FakeChainClient:
    def __init__(self, worker: str, description_hash: str) -> None:
        self.aio = _FakeAsyncChain(worker, description_hash)


class _FakeIndex:
    def __init__(self, task_id: str, worker: str) -> None:
        self._task_id = task_id
        self._worker = worker

    async def awards_for(self, _addresses: list[str]):
        return [SimpleNamespace(task_id=self._task_id, worker=self._worker)]


class _NeverCalledExecutor:
    async def execute(self, **_kwargs):
        raise AssertionError("LocalCapabilityExecutor should not run for Team 3B payloads")


class _FakeTeam3BDispatcher:
    def __init__(self) -> None:
        self.dispatched_tasks = []
        self.closed = False

    async def dispatch_with_tracking(self, task, *, on_submitted=None):
        self.dispatched_tasks.append(task)
        if on_submitted:
            await on_submitted("job-3b-1", "deadbeef")
        return {
            "task_id": task.task_id,
            "job_id": "job-3b-1",
            "status": "completed",
            "receipt": {"execution": {"output_hash": "ab" * 32}},
            "proof_verifications": [{"proof_format": "tee_attestation", "verified": True}],
        }

    async def aclose(self) -> None:
        self.closed = True


class AwardWatcherTeam3BTests(unittest.IsolatedAsyncioTestCase):
    async def test_routes_team3b_payload_through_dispatcher_and_records_artifact(self) -> None:
        worker = "0x1111111111111111111111111111111111111111"
        task_id = "0x" + "aa" * 32

        with tempfile.TemporaryDirectory() as folder:
            event_store = SQLiteEventStore(Path(folder) / "events.sqlite")
            details_store = SQLiteTaskDetailsStore(Path(folder) / "details.sqlite")

            payload = json.dumps({"model_id": "toy_linear", "input_data_base64": "AAAA"})
            details = TaskDetails(
                title="Run linear model",
                description="Execute model in Team 3B",
                input=TaskInput(type="text", content=payload),
            )
            description_hash = await details_store.put_details(details)

            await event_store.write_event({
                "event_type": "decision_evaluated",
                "agent_id": "agent-1",
                "task_id": task_id,
                "decision": {"suitable": True, "required_capabilities": ["text_analysis"]},
            })

            dispatcher = _FakeTeam3BDispatcher()
            client = _FakeChainClient(worker, description_hash)
            watcher = AwardWatcher(
                client=client,
                index=_FakeIndex(task_id, worker),
                wallets=_FakeWalletManager(worker),
                agent_ids=["agent-1"],
                event_store=event_store,
                details_store=details_store,
                executor=_NeverCalledExecutor(),
                team3b_dispatcher_factory=lambda _aid, _w: dispatcher,
            )

            worked = await watcher.check_once()
            self.assertEqual(worked, 1)
            self.assertEqual(len(dispatcher.dispatched_tasks), 1)
            self.assertTrue(dispatcher.closed)
            self.assertEqual(client.aio.recorded_artifacts, [(task_id, "0x" + "ab" * 32)])

            ledger = await event_store.get_execution(task_id)
            self.assertEqual(ledger["status"], "completed")
            self.assertEqual(ledger["detail"]["artifact_tx"], "0x" + "11" * 32)
