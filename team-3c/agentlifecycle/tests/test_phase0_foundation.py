"""Phase 0 shared foundation: wallets, task details, live bid environment."""

import asyncio
import os
import unittest
from decimal import Decimal
from unittest.mock import patch

from eth_account import Account
from eth_account.messages import encode_defunct

from agents.models import AgentDefinition
from bidding.models import (
    BidPolicyConfig,
    BidRequest,
    BidSubmissionReceipt,
    BidSubmissionResult,
    BidSubmissionStatus,
)
from bidding.policy import calculate_bid
from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask
from interfaces.market_index import IndexedAward, IndexedTask, InMemoryMarketIndex
from market.metadata import (
    SQLiteTaskDetailsStore,
    TaskDetails,
    TaskInput,
    TaskResult,
    canonical_bytes,
    content_hash,
    verify_details,
)
from runtime.runtime import MarketAgent
from wallet.local_wallet import (
    EnvWalletManager,
    LocalWallet,
    WalletConfigurationError,
    env_var_for_agent,
)

KEY = "0x" + "11" * 32


class WalletTests(unittest.TestCase):
    def test_key_never_shown_and_signature_recovers(self):
        wallet = LocalWallet(KEY, label="t")
        self.assertNotIn("1111", repr(wallet))
        signature = wallet.sign_message("challenge")
        self.assertTrue(signature.startswith("0x"))
        self.assertEqual(
            Account.recover_message(encode_defunct(text="challenge"), signature=signature),
            wallet.address,
        )

    def test_bad_key_message_does_not_echo_key(self):
        with self.assertRaises(WalletConfigurationError) as caught:
            LocalWallet("0x1234secret")
        self.assertNotIn("secret", str(caught.exception))

    def test_env_var_rule_and_manager(self):
        self.assertEqual(env_var_for_agent("text-analyst"), "AGENT_WALLET_KEY_TEXT_ANALYST")
        with patch.dict(os.environ, {"AGENT_WALLET_KEY_TEXT_ANALYST": KEY}, clear=True):
            manager = EnvWalletManager()
            address = asyncio.run(manager.get_wallet_address("text-analyst"))
            self.assertEqual(address, LocalWallet(KEY).address)
            self.assertIsNone(asyncio.run(manager.get_wallet_address("other")))


class TaskDetailsTests(unittest.IsolatedAsyncioTestCase):
    def _details(self, **extra):
        return TaskDetails(
            title="Word count",
            description="Count the words in the attached text.",
            input=TaskInput(type="text", content="one two three"),
            **extra,
        )

    def test_hash_is_canonical_and_order_independent(self):
        a = self._details()
        b = TaskDetails.model_validate_json(canonical_bytes(a).decode())
        self.assertEqual(content_hash(a), content_hash(b))
        self.assertTrue(content_hash(a).startswith("0x"))
        self.assertEqual(len(content_hash(a)), 66)
        self.assertTrue(verify_details(a, content_hash(a).upper().replace("0X", "0x")))
        self.assertNotEqual(content_hash(a), content_hash(self._details(salt="2")))

    def test_unknown_fields_are_rejected(self):
        with self.assertRaises(Exception):
            TaskDetails(title="t", description="d", surprise=1)

    async def test_store_round_trip_and_tamper_check(self):
        store = SQLiteTaskDetailsStore(":memory:")
        details = self._details()
        digest = await store.put_details(details)
        self.assertEqual(await store.get_details(digest), details)
        self.assertIsNone(await store.get_details("0x" + "00" * 32))
        with store._connect() as db:  # simulate a tampered row
            db.execute("UPDATE task_details SET canonical_json=replace(canonical_json,'three','four')")
        with self.assertRaises(ValueError):
            await store.get_details(digest)

    async def test_results_are_stored_by_content_hash(self):
        store = SQLiteTaskDetailsStore(":memory:")
        result = TaskResult(
            task_id="0x" + "AB" * 32, agent_id="text-analyst",
            worker_address="0x" + "1" * 40, capabilities=["analyze_text"],
            outputs={"analyze_text": {"word_count": 3}}, produced_at=1.0,
        )
        digest = await store.put_result(result)
        self.assertEqual(await store.get_result(digest), result)
        rows = await store.results_for_task("0x" + "ab" * 32)
        self.assertEqual([h for h, _ in rows], [digest])


class InMemoryIndexTests(unittest.IsolatedAsyncioTestCase):
    async def test_fake_index_behaves_like_contract(self):
        index = InMemoryMarketIndex()
        task = IndexedTask(
            task_id="0x" + "01" * 32, creator="0xC", description_hash="0x" + "02" * 32,
            deadline=10, bounty_units=100, status="Open", created_block=5, funded_units=100,
        )
        index.add_task(task)
        self.assertTrue(task.fully_funded)
        index.add_award(IndexedAward(task.task_id, "0xAbC", 7, "0xtx:0"))
        self.assertEqual((await index.get_task(task.task_id)).status, "InProgress")
        self.assertEqual(len(await index.awards_for(["0xabc"])), 1)
        self.assertEqual(await index.list_tasks(status="Open"), [])


def _live_task(environment="galileo"):
    return MarketplaceTask(
        task_id="0x" + "aa" * 32, description="d", bounty_amount=100.0,
        market_context={"environment": environment},
    )


class LiveEnvironmentTests(unittest.IsolatedAsyncioTestCase):
    def test_galileo_policy_marks_proposal_live(self):
        request = BidRequest(
            agent_id="a1", task=_live_task(),
            decision=DecisionResult(task_id="0x" + "aa" * 32, suitable=True, match_score=0.9),
        )
        proposal = calculate_bid(
            request, BidPolicyConfig(currency="TEST", environment="galileo"), now=0
        )
        self.assertEqual(proposal.environment, "galileo")
        self.assertEqual(proposal.currency, "TEST")
        self.assertEqual(proposal.bid_amount, Decimal("80.00"))
        self.assertTrue(proposal.proposal_id.startswith("galileo-bid-"))
        sim = calculate_bid(request, BidPolicyConfig(), now=0)
        self.assertTrue(sim.proposal_id.startswith("sim-bid-"))

    def _agent(self):
        from unittest.mock import AsyncMock, MagicMock
        registry = MagicMock()
        registry.update = AsyncMock()
        return MarketAgent(
            AgentDefinition(agent_id="a1", name="A"), registry,
            marketplace=MagicMock(), decision_engine=MagicMock(),
            bidding_engine=MagicMock(), capability_registry=MagicMock(),
            history_writer=MagicMock(), execution_dispatcher=MagicMock(),
        )

    def _submitted(self, environment):
        return BidSubmissionResult(
            status=BidSubmissionStatus.SUBMITTED, agent_id="a1", task_id="0x" + "aa" * 32,
            receipt=BidSubmissionReceipt(
                proposal_id="p", agent_id="a1", task_id="0x" + "aa" * 32,
                submission_id="0xtx", environment=environment,
            ),
        )

    def test_runtime_accepts_receipt_only_from_task_environment(self):
        agent = self._agent()
        request = BidRequest(
            agent_id="a1", task=_live_task("galileo"),
            decision=DecisionResult(task_id="0x" + "aa" * 32, suitable=True, match_score=0.9),
        )
        ok = agent._validate_runtime_result(request, self._submitted("galileo"))
        self.assertEqual(ok.status, BidSubmissionStatus.SUBMITTED)
        wrong = agent._validate_runtime_result(request, self._submitted("simulation"))
        self.assertEqual(wrong.status, BidSubmissionStatus.UNRESOLVED)

    def test_cycle_interval_is_configurable(self):
        from unittest.mock import AsyncMock, MagicMock
        registry = MagicMock(); registry.update = AsyncMock()
        with self.assertRaises(ValueError):
            MarketAgent(
                AgentDefinition(agent_id="a1", name="A"), registry,
                marketplace=MagicMock(), decision_engine=MagicMock(),
                bidding_engine=MagicMock(), capability_registry=MagicMock(),
                history_writer=MagicMock(), execution_dispatcher=MagicMock(),
                cycle_interval_seconds=0,
            )


    async def test_decision_event_has_top_level_task_id_and_environment(self):
        from unittest.mock import AsyncMock, MagicMock, patch as _patch
        registry = MagicMock(); registry.update = AsyncMock()
        task = _live_task("galileo")
        marketplace = MagicMock(); marketplace.get_available_tasks = AsyncMock(return_value=[task])
        engine = MagicMock(); engine.evaluate_tasks = AsyncMock(return_value=[
            DecisionResult(task_id=task.task_id, suitable=False, match_score=0.1)
        ])
        history = MagicMock(); history.write_event = AsyncMock()
        agent = MarketAgent(
            AgentDefinition(agent_id="a1", name="A"), registry,
            marketplace=marketplace, decision_engine=engine,
            bidding_engine=MagicMock(), capability_registry=MagicMock(),
            history_writer=history, execution_dispatcher=MagicMock(),
        )

        async def stop(_seconds):
            agent._stop_event.set()

        with _patch("runtime.runtime.asyncio.sleep", new=stop):
            await agent._decision_cycle()
        events = [c.args[0] for c in history.write_event.await_args_list]
        decision_event = next(e for e in events if e["event_type"] == "decision_evaluated")
        self.assertEqual(decision_event["task_id"], task.task_id)
        self.assertEqual(decision_event["environment"], "galileo")


if __name__ == "__main__":
    unittest.main()
