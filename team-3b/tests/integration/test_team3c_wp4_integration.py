"""Cross-team integration test: Team 3C WP4 dispatcher <-> Team 3B Inference & Verification APIs."""
from __future__ import annotations

import base64
import sys
from pathlib import Path
from types import SimpleNamespace

import fakeredis.aioredis as fakeredis
import httpx
import pytest
from eth_account import Account
from eth_account.messages import encode_defunct

from common.model_registry import ModelRegistry
from inference.app import app as inference_app
from inference.auth import Challenges
from inference.engine import InferenceEngine
from inference.jobs import JobService
from inference.tee_runtime import TEERuntime
from proof_generator.zkml_prover import ZkMLProver
from tests.onnx_fixtures import linear_model_bytes, tensor_bytes
from tests.property.test_model_registry_prop import MockStorageBackend
from verification.app import create_app as create_verification_app
from verification.interface import VerificationInterface
from verification.resolver import StorageProofResolver
from verification.verifiers import ConcreteTEEVerifier, ConcreteZkMLVerifier

TEAM3C_ROOT = Path(__file__).resolve().parents[3] / "team-3c" / "agentlifecycle"
if str(TEAM3C_ROOT) not in sys.path:
    sys.path.insert(0, str(TEAM3C_ROOT))

from wp4.event_store import SQLiteEventStore  # noqa: E402
from wp4.orchestration import AcceptedTaskExecutionService  # noqa: E402
from wp4.team3b import Team3BConfig, Team3BExecutionDispatcher  # noqa: E402


class _EthAccountSigner:
    def __init__(self, account: Account) -> None:
        self._account = account
        self.wallet_address = account.address

    def sign_message(self, message: str) -> str:
        signed = self._account.sign_message(encode_defunct(text=message))
        sig = signed.signature.hex()
        return sig if sig.startswith("0x") else f"0x{sig}"


class _DualASGITransport(httpx.AsyncBaseTransport):
    def __init__(self, inference_asgi, verification_asgi) -> None:
        self._inference = httpx.ASGITransport(app=inference_asgi)
        self._verification = httpx.ASGITransport(app=verification_asgi)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "inference.local":
            return await self._inference.handle_async_request(request)
        if request.url.host == "verify.local":
            return await self._verification.handle_async_request(request)
        raise RuntimeError(f"Unexpected host: {request.url.host}")


@pytest.mark.asyncio
async def test_team3c_wp4_dispatches_and_verifies_against_real_team3b_apis(tmp_path: Path) -> None:
    worker = Account.create()
    task_id = "0x" + "ab" * 32

    redis_client = fakeredis.FakeRedis(decode_responses=False)
    storage = MockStorageBackend()
    registry = ModelRegistry(redis_client, storage)
    model_bytes = linear_model_bytes()
    cid = await storage.upload(model_bytes)
    await registry.register("toy_linear", cid, model_bytes, architecture="linear")

    tee = TEERuntime("sgx")
    tee.initialize()
    engine = InferenceEngine(registry=registry, tee=tee, redis_client=redis_client, timeout_s=30.0)
    prover = ZkMLProver(registry, proving_key_store=tmp_path / "keys", backend="development")

    async def lookup_worker(tid: str) -> str:
        assert tid == task_id
        return worker.address

    inference_app.state.redis_client = redis_client
    inference_app.state.storage_backend = storage
    inference_app.state.model_registry = registry
    inference_app.state.tee_runtime = tee
    inference_app.state.inference_engine = engine
    inference_app.state.zkml_prover = prover
    inference_app.state.challenges = Challenges(redis_client, lookup_worker)
    job_service = JobService(redis_client, engine, tee, prover, max_concurrent=4, timeout_s=30.0)
    inference_app.state.job_service = job_service

    tee_verifier = ConcreteTEEVerifier({tee.enclave.signer_id: tee.enclave.public_key_bytes})
    zkml_verifier = ConcreteZkMLVerifier()
    verification_iface = VerificationInterface(
        tee_verifier,
        zkml_verifier,
        StorageProofResolver(storage=storage),
    )
    verification_app = create_verification_app(verification_iface)

    store = SQLiteEventStore(tmp_path / "wp4.sqlite3")
    config = Team3BConfig(
        inference_url="http://inference.local",
        verification_url="http://verify.local",
        wallet_address=worker.address,
        poll_interval_seconds=0.05,
        job_timeout_seconds=30.0,
    )
    client = httpx.AsyncClient(transport=_DualASGITransport(inference_app, verification_app))
    dispatcher = Team3BExecutionDispatcher(config, _EthAccountSigner(worker), store, client=client)
    service = AcceptedTaskExecutionService(dispatcher, store)

    raw_tensor = tensor_bytes(2)
    task = SimpleNamespace(
        task_id=task_id,
        status="inprogress",
        market_context={
            "model_id": "toy_linear",
            "input_data_base64": base64.b64encode(raw_tensor).decode("ascii"),
        },
    )

    try:
        result = await service.on_bid_accepted(task, agent_id="agent-text-analyst")
    finally:
        await job_service.shutdown()
        await client.aclose()
        await redis_client.close()

    assert result["status"] == "completed"
    assert result["receipt"]["execution"]["model_id"] == "toy_linear"
    verifications = {v["proof_format"]: v["verified"] for v in result["proof_verifications"]}
    assert verifications == {"tee_attestation": True, "zkml_snark": True}

    ledger = await store.get_execution(task_id)
    assert ledger is not None
    assert ledger["status"] == "completed"
    assert ledger["job_id"] == result["job_id"]
