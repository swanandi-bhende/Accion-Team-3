"""Stream B: real capabilities, agents, executor, award + settlement watchers."""

import unittest

from agents.team3c_agents import (
    TEAM3C_AGENT_SPECS,
    TEAM3C_CAPABILITY_CATALOGUE,
    TEAM3C_HANDLERS,
    register_team3c_capabilities,
    team3c_agent_definitions,
)
from execution.active_tasks import make_active_task_counter
from execution.award_watcher import AwardWatcher
from execution.local_executor import LocalCapabilityExecutor
from execution.settlement_watcher import SettlementWatcher
from interfaces.market_index import IndexedAward, IndexedTask, InMemoryMarketIndex
from market.metadata import SQLiteTaskDetailsStore, TaskDetails, TaskInput
from runtime.capability_registry import InMemoryCapabilityRegistry
from runtime.team3c_capabilities import csv_statistics, extract_keywords, summarize_text
from tests.local_chain import LocalTeamAChain
from wp4.event_store import SQLiteEventStore


class CapabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_extract_keywords_exact(self):
        out = await extract_keywords("Agents bid. Agents win! The agents earn tokens, tokens.")
        self.assertEqual(out["keywords"][:3], [
            {"word": "agents", "count": 3}, {"word": "tokens", "count": 2},
            {"word": "bid", "count": 1},
        ])
        self.assertEqual(out["total_tokens"], 9)
        self.assertEqual(out["method"], "frequency")

    async def test_summary_keeps_original_order(self):
        text = ("Budget review is on Monday. Lunch was nice. "
                "The budget needs a budget cut. Weather was sunny.")
        out = await summarize_text(text)
        self.assertEqual(out["sentence_count"], 4)
        self.assertEqual(out["sentences_selected"], 2)
        self.assertEqual(out["summary"],
                         "Budget review is on Monday. The budget needs a budget cut.")

    async def test_csv_statistics_exact(self):
        out = await csv_statistics("region,units,price\nnorth,10,2.5\nsouth,20,3.5\neast,30,\n")
        self.assertEqual(out["rows"], 3)
        self.assertEqual(out["columns"], ["region", "units", "price"])
        self.assertEqual(out["non_numeric"], ["region"])
        self.assertEqual(out["numeric"]["units"],
                         {"count": 3, "mean": 20.0, "min": 10.0, "max": 30.0, "stdev": 10.0})
        self.assertEqual(out["numeric"]["price"]["count"], 2)
        self.assertEqual(out["numeric"]["price"]["mean"], 3.0)

    async def test_bad_inputs(self):
        for handler in (extract_keywords, summarize_text, csv_statistics):
            with self.subTest(handler=handler.__name__):
                with self.assertRaises(TypeError):
                    await handler(123)
                with self.assertRaises(ValueError):
                    await handler("   ")
        with self.assertRaises(ValueError):
            await csv_statistics("only,a,header\n")

    def test_agents_catalogue_and_handlers_agree(self):
        self.assertEqual(set(TEAM3C_HANDLERS), TEAM3C_CAPABILITY_CATALOGUE.ids)
        for _, manifest in TEAM3C_AGENT_SPECS.values():
            self.assertTrue(set(manifest) <= set(TEAM3C_HANDLERS))

    def test_definitions_use_each_agents_own_wallet(self):
        chain = LocalTeamAChain()
        wallets = _Wallets({"text-analyst": chain.wallet(1, test_tokens=0),
                            "summarizer": chain.wallet(2, test_tokens=0),
                            "data-analyst": chain.wallet(3, test_tokens=0)})
        definitions = {d.agent_id: d for d in team3c_agent_definitions(wallets)}
        self.assertEqual(definitions["data-analyst"].capability_manifest, ["csv_statistics"])
        self.assertEqual(definitions["summarizer"].wallet_address,
                         wallets.wallet_for("summarizer").address)
        self.assertEqual(len({d.wallet_address for d in definitions.values()}), 3)


class _Wallets:
    def __init__(self, mapping):
        self.mapping = mapping

    def wallet_for(self, agent_id):
        return self.mapping[agent_id]


class WorkAndSettlementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.chain = LocalTeamAChain()
        self.c = self.chain.client
        self.creator = self.chain.wallet(0)
        self.agent = self.chain.wallet(1, test_tokens=0)
        self.other = self.chain.wallet(2, test_tokens=0)
        self.wallets = _Wallets({"text-analyst": self.agent})
        self.details = SQLiteTaskDetailsStore(":memory:")
        self.events = SQLiteEventStore(":memory:")
        self.index = InMemoryMarketIndex()
        registry = InMemoryCapabilityRegistry()
        register_team3c_capabilities(registry)
        self.executor = LocalCapabilityExecutor(
            registry, self.details, {"text-analyst": ["analyze_text", "extract_keywords"]},
            clock=lambda: 1.0,
        )
        self.awards = AwardWatcher(
            client=self.c, index=self.index, wallets=self.wallets,
            agent_ids=["text-analyst"], event_store=self.events,
            details_store=self.details, executor=self.executor,
        )
        self.settler = SettlementWatcher(
            client=self.c, index=self.index, wallets=self.wallets,
            agent_ids=["text-analyst"], event_store=self.events,
        )

    async def _awarded_task(self, *, winner=None, fund=True, decided=True, text="one two three"):
        winner = winner or self.agent
        digest = await self.details.put_details(TaskDetails(
            title="Count", description="Count the words.",
            input=TaskInput(type="text", content=text),
        ))
        bounty = self.c.to_units(10)
        _, task_id = self.c.create_task(self.creator, digest, self.chain.now() + 3600, bounty)
        if fund:
            self.c.approve_escrow(self.creator, bounty)
            self.c.deposit(self.creator, task_id, bounty)
        self.c.place_bid(winner, task_id, self.c.to_units(8), 600)
        self.c.accept_bid(self.creator, task_id, winner.address)
        self.index.add_task(IndexedTask(
            task_id=task_id, creator=self.creator.address, description_hash=digest,
            deadline=0, bounty_units=bounty, status="Open", created_block=1,
            funded_units=bounty if fund else 0,
        ))
        self.index.add_award(IndexedAward(task_id, winner.address, 2, f"{task_id}:award"))
        if decided:
            await self.events.write_event({
                "event_type": "decision_evaluated", "agent_id": "text-analyst",
                "task_id": task_id, "environment": "galileo",
                "decision": {"task_id": task_id, "suitable": True,
                             "required_capabilities": ["analyze_text"]},
            })
        return task_id

    async def test_award_work_artifact_then_settlement(self):
        task_id = await self._awarded_task()
        counter = make_active_task_counter(self.index, self.wallets)
        self.assertEqual(await counter("text-analyst"), 1)

        self.assertEqual(await self.awards.check_once(), 1)
        ledger = await self.events.get_execution(task_id)
        self.assertEqual(ledger["status"], "completed")
        result_hash = ledger["detail"]["result_hash"]
        self.assertEqual(self.c.artifact_hash(task_id), result_hash)
        result = await self.details.get_result(result_hash)
        self.assertEqual(result.outputs["analyze_text"], {"character_count": 13, "word_count": 3})
        self.assertEqual(result.executed_by, "local")
        types = [e["event_type"] for e in await self.events.list_events(task_id=task_id)]
        for expected in ("award_received", "execution_started",
                         "execution_succeeded", "artifact_recorded"):
            self.assertIn(expected, types)

        self.assertEqual(await self.awards.check_once(), 0)  # no second run
        from wp4.metrics import OutcomeMetrics
        snapshot = await OutcomeMetrics(self.events).snapshot(agent_id="text-analyst")
        self.assertEqual(snapshot["execution"]["completed"], 1)
        self.assertEqual(snapshot["execution"]["completion_rate"], 1.0)

        # Creator reviews the result and marks the task complete.
        self.c.mark_complete(self.creator, task_id)
        self.index.update_task(task_id, status="Completed")
        self.assertEqual(await counter("text-analyst"), 0)
        before = self.c.token_balance(self.agent.address)
        self.assertEqual(await self.settler.check_once(), 1)
        self.assertEqual(self.c.token_balance(self.agent.address) - before, self.c.to_units("8.1"))
        self.assertEqual(self.c.get_task(task_id).status, "Settled")
        settled = (await self.events.list_events(event_type="settlement_submitted"))[0]
        self.assertEqual(settled["worker_amount_units"], str(self.c.to_units("8.1")))
        self.assertEqual(await self.settler.check_once(), 0)

    async def test_other_winner_is_ignored(self):
        task_id = await self._awarded_task(winner=self.other)
        self.assertEqual(await self.awards.check_once(), 0)
        self.assertIsNone(await self.events.get_execution(task_id))

    async def test_unfunded_task_waits(self):
        task_id = await self._awarded_task(fund=False)
        self.assertEqual(await self.awards.check_once(), 0)
        self.assertEqual(await self.awards.check_once(), 0)
        waits = await self.events.list_events(event_type="execution_waiting_for_funding")
        self.assertEqual(len(waits), 1)
        bounty = self.c.to_units(10)
        self.c.approve_escrow(self.creator, bounty)
        self.c.deposit(self.creator, task_id, bounty)
        self.assertEqual(await self.awards.check_once(), 1)

    async def test_missing_decision_fails_honestly(self):
        task_id = await self._awarded_task(decided=False)
        self.assertEqual(await self.awards.check_once(), 1)
        ledger = await self.events.get_execution(task_id)
        self.assertEqual(ledger["status"], "execution_failed")
        self.assertIsNone(self.c.artifact_hash(task_id))

    async def test_artifact_retry_after_chain_failure(self):
        from unittest.mock import patch
        from chain.errors import ChainConnectionError
        task_id = await self._awarded_task()
        with patch.object(self.c, "record_artifact", side_effect=ChainConnectionError("down")):
            await self.awards.check_once()
        self.assertEqual((await self.events.get_execution(task_id))["status"], "artifact_pending")
        self.assertIsNone(self.c.artifact_hash(task_id))
        await self.awards.check_once()
        self.assertEqual((await self.events.get_execution(task_id))["status"], "completed")
        self.assertIsNotNone(self.c.artifact_hash(task_id))

    async def test_executor_refuses_capability_outside_manifest(self):
        details = TaskDetails(title="t", description="d",
                              input=TaskInput(type="text", content="x y"))
        outcome = await self.executor.execute(
            agent_id="text-analyst", worker_address=self.agent.address, task_id="0x1",
            required_capabilities=["csv_statistics"], details=details,
        )
        self.assertEqual(outcome.status, "failed")
        self.assertIn("manifest", outcome.error)


if __name__ == "__main__":
    unittest.main()
