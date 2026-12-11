"""END-TO-END: the whole Team 3C service + HTTP API against Team 3A's real
contract code (local test chain). This is the integration proof (manual C5).

Real: Team3CService wiring, WP1 runtime with 3 agents, WP2 Decision Engine
(two-step flow), WP3 Bidding Engine + live bid adapter, WP4 event store,
market indexer, live feed, award + settlement watchers, the HTTP API, and
Team 3A's contracts. Scripted: only the LLM's answers (labelled test double),
because unit tests must not call a paid/free external LLM.
"""

import json
import os
import re
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

from agents.team3c_agents import team3c_agent_definitions
from app.api import create_app
from app.service import Team3CService
from decision_engine.models.decision import DecisionBatch, TaskDecision
from decision_engine.task_reading.models import TaskRequirementsAnswer, TaskRequirementsBatch
from demo_decision_engine import InMemoryAgentRegistry
from market.metadata import SQLiteTaskDetailsStore
from tests.fake_models import FakeStructuredChatModel
from tests.local_chain import LocalTeamAChain
from wp4.event_store import SQLiteEventStore

READ_RULES = [  # (phrase in description, capabilities, unsupported needs)
    ("count the words", ["analyze_text"], []),
    ("summary", ["summarize_text"], []),
    ("csv", ["csv_statistics"], []),
    ("translate", [], ["translation into French"]),
]
_READER_TASK = re.compile(r'\{"task_id": "(0x[0-9a-f]{64})", "description": "((?:[^"\\]|\\.)*)"\}')
_TASK_ID = re.compile(r'"task_id": "(0x[0-9a-f]{64})"')


def _prompt_text(prompt) -> str:
    return "\n".join(m.content for m in prompt.to_messages())


def _read(prompt):
    answers = []
    for task_id, description in _READER_TASK.findall(_prompt_text(prompt)):
        text = json.loads(f'"{description}"').lower()
        capabilities, unsupported = [], []
        for phrase, caps, needs in READ_RULES:
            if phrase in text:
                capabilities, unsupported = caps, needs
                break
        answers.append(TaskRequirementsAnswer(
            task_id=task_id, required_capabilities=capabilities,
            unsupported_requirements=unsupported, reasoning="[scripted test reading]",
        ))
    return TaskRequirementsBatch(tasks=answers)


def _judge(prompt):
    ids = list(dict.fromkeys(_TASK_ID.findall(_prompt_text(prompt))))
    return DecisionBatch(decisions=[
        TaskDecision(task_id=i, match_score=0.9, suitable=True, reasoning="[scripted] fits")
        for i in ids
    ])


class _Wallets:
    def __init__(self, mapping):
        self.mapping = mapping

    def wallet_for(self, agent_id):
        return self.mapping[agent_id]


def _wait(condition, timeout=60.0, what="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what}")


class EndToEndTests(unittest.TestCase):
    def test_create_bid_accept_work_complete_settle(self):
        chain = LocalTeamAChain()
        c = chain.client
        creator = chain.wallet(0)
        agents = {
            "text-analyst": chain.wallet(1, test_tokens=0),
            "summarizer": chain.wallet(2, test_tokens=0),
            "data-analyst": chain.wallet(3, test_tokens=0),
        }
        wallets = _Wallets(agents)
        registry = InMemoryAgentRegistry()
        model = FakeStructuredChatModel(
            by_schema={TaskRequirementsBatch: _read, DecisionBatch: _judge}
        )

        # Real database FILES, as in production: several agents write events
        # at the same time and SQLite file locking (WAL + busy timeout)
        # handles that; shared in-memory databases do not.
        folder = tempfile.mkdtemp()

        async def factory():
            for definition in team3c_agent_definitions(wallets):
                await registry.register(definition)
            return await Team3CService.build(
                model=model, client=c, wallets=wallets, registry=registry,
                events=SQLiteEventStore(os.path.join(folder, "events.sqlite3")),
                details=SQLiteTaskDetailsStore(os.path.join(folder, "market.sqlite3")),
                index_database=os.path.join(folder, "index.sqlite3"),
                cycle_interval_seconds=0.2, loop_seconds=0.2, adapter_timeout_seconds=10,
            )

        with TestClient(create_app(factory)) as api:
            health = api.get("/api/health").json()
            self.assertEqual(health["agents_active"], 3)

            def create(title, description, input_type, content, salt):
                details = api.post("/api/task-details", json={
                    "title": title, "description": description,
                    "input": {"type": input_type, "content": content},
                    "created_by": creator.address, "salt": salt,
                }).json()
                bounty = c.to_units(10)
                _, task_id = c.create_task(
                    creator, details["description_hash"], chain.now() + 7200, bounty
                )
                c.approve_escrow(creator, bounty)
                c.deposit(creator, task_id, bounty)
                return task_id

            t_count = create("Word count", "Count the words and characters in the attached "
                             "text and report the totals.", "text",
                             "Agents bid on tasks. Agents earn tokens.", "1")
            t_summary = create("Meeting summary", "Write a short extractive summary of the "
                               "attached meeting notes.", "text",
                               "Budget review is Monday. Lunch was nice. "
                               "The budget needs a budget cut.", "2")
            t_csv = create("Sales stats", "Compute descriptive statistics for each numeric "
                           "column of the attached CSV sales data.", "csv",
                           "region,units\nnorth,10\nsouth,30\n", "3")
            t_translate = create("Translation", "Translate the attached text into French.",
                                 "text", "Hello world.", "4")

            def bidders(task_id):
                return {e.args["bidder"] for e in
                        c.get_events("BidPlaced", 0, c.block_number(), {"taskId": task_id})}

            _wait(lambda: len(bidders(t_count)) == 2 and bidders(t_summary)
                  and bidders(t_csv), what="real bids on chain")
            self.assertEqual(bidders(t_count),
                             {agents["text-analyst"].address, agents["summarizer"].address})
            self.assertEqual(bidders(t_summary), {agents["summarizer"].address})
            self.assertEqual(bidders(t_csv), {agents["data-analyst"].address})
            # Bid price = 80% of the 10 TEST bounty (WP3 policy).
            self.assertEqual(c.from_units(c.get_bid(t_csv, agents["data-analyst"].address)
                                          .price_units), 8)

            # The out-of-scope task: decisions recorded, nobody bid.
            _wait(lambda: len(api.get(f"/api/tasks/{t_translate}").json()["decisions"]) == 3,
                  what="decisions on the translation task")
            detail = api.get(f"/api/tasks/{t_translate}").json()
            self.assertEqual(detail["bids"], [])
            self.assertTrue(all(not d["suitable"] and "capability_missing" in d["rejection_reasons"]
                                for d in detail["decisions"]))

            # API view of the word-count task.
            detail = _wait(lambda: (lambda d: d if d["task"]["bid_count"] == 2 else None)(
                api.get(f"/api/tasks/{t_count}").json()), what="indexed bids")
            self.assertEqual(detail["task"]["title"], "Word count")
            self.assertEqual({b["agent_id"] for b in detail["bids"]},
                             {"text-analyst", "summarizer"})
            self.assertEqual(detail["task"]["bounty"], "10")

            # Creator accepts the Text Analyst's bid.
            c.accept_bid(creator, t_count, agents["text-analyst"].address)
            _wait(lambda: c.artifact_hash(t_count), what="artifact on chain")
            detail = _wait(lambda: (lambda d: d if d["results"] else None)(
                api.get(f"/api/tasks/{t_count}").json()), what="result in API")
            result = detail["results"][0]
            self.assertEqual(result["agent_id"], "text-analyst")
            self.assertEqual(result["outputs"]["analyze_text"]["word_count"], 7)
            self.assertEqual(c.artifact_hash(t_count), result["result_hash"])

            # Creator reviews the result and marks the task complete -> agent settles.
            before = c.token_balance(agents["text-analyst"].address)
            c.mark_complete(creator, t_count)
            _wait(lambda: c.get_task(t_count).status == "Settled", what="settlement")
            self.assertEqual(c.token_balance(agents["text-analyst"].address) - before,
                             c.to_units("8.1"))
            detail = _wait(lambda: (lambda d: d if d["settlement"] else None)(
                api.get(f"/api/tasks/{t_count}").json()), what="settlement in API")
            self.assertEqual(detail["settlement"]["worker_amount"], "8.1")
            self.assertEqual(detail["task"]["worker_agent_id"], "text-analyst")

            # The losing Summarizer's bid slot on the word-count task is freed.
            _wait(lambda: any(e["agent_id"] == "summarizer" and e["task_id"] == t_count
                              for e in api.get("/api/events?event_type=bid_slot_released")
                              .json()["events"]), what="bid slot release")

            agents_view = {a["agent_id"]: a for a in api.get("/api/agents").json()["agents"]}
            self.assertEqual({a["state"] for a in agents_view.values()}, {"ACTIVE"})
            self.assertEqual(agents_view["text-analyst"]["balances"]["token"], "8.1")
            metrics = api.get("/api/metrics").json()
            self.assertGreaterEqual(metrics["decisions"]["evaluated"], 10)
            self.assertEqual(api.post("/api/agents/summarizer/pause").json()["state"], "PAUSED")
            self.assertEqual(api.post("/api/agents/summarizer/pause").status_code, 409)
            self.assertEqual(api.post("/api/agents/summarizer/resume").json()["state"], "ACTIVE")
            self.assertEqual(api.get("/api/tasks/0x" + "00" * 32).status_code, 404)

        # Service stopped cleanly with the TestClient context.
        self.assertTrue(all(a["state"] for a in agents_view.values()))


if __name__ == "__main__":
    unittest.main()
