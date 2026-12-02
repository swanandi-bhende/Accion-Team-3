"""Stream A: indexer, live feed, live bid adapter and bid-slot release,
against Team 3A's real contract code on the local test chain."""

import unittest
from decimal import Decimal
from unittest.mock import patch

from bidding.engine import BiddingEngine
from bidding.live_adapter import LiveTeamABidAdapter
from bidding.models import (
    BidPolicyConfig,
    BidRequest,
    BidSubmissionReason,
    BidSubmissionStatus,
    SubmissionLookupStatus,
)
from chain.errors import ChainRevertError, ChainTransactionTimeout
from decision_engine.models.decision import DecisionResult
from market.bid_slots import BidSlotReleaser
from market.indexer import ChainMarketIndexer
from market.live_feed import LiveTaskFeed
from market.metadata import SQLiteTaskDetailsStore, TaskDetails, TaskInput
from tests.local_chain import LocalTeamAChain
from wp4.event_store import SQLiteEventStore


class _Wallets:
    """Minimal EnvWalletManager stand-in (agent_id -> LocalWallet)."""

    def __init__(self, mapping):
        self.mapping = mapping

    def wallet_for(self, agent_id):
        return self.mapping[agent_id]


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.chain = LocalTeamAChain()
        self.client = self.chain.client
        self.creator = self.chain.wallet(0)
        self.agent = self.chain.wallet(1, test_tokens=0)
        self.rival = self.chain.wallet(2, test_tokens=0)
        self.details = SQLiteTaskDetailsStore(":memory:")

    async def _task(self, *, bounty="10", fund=True, details=True, salt="1"):
        c = self.client
        description_hash = "0x" + "ee" * 32
        if details:
            description_hash = await self.details.put_details(TaskDetails(
                title="Word count", description="Count the words in the text.",
                input=TaskInput(type="text", content="secret input one two"), salt=salt,
            ))
        _, task_id = c.create_task(
            self.creator, description_hash, self.chain.now() + 3600, c.to_units(bounty)
        )
        if fund:
            c.approve_escrow(self.creator, c.to_units(bounty))
            c.deposit(self.creator, task_id, c.to_units(bounty))
        return task_id


class IndexerTests(_Base):
    async def test_follows_the_whole_lifecycle_once(self):
        c = self.client
        index = ChainMarketIndexer(c, ":memory:")
        self.assertEqual(await index.list_tasks(), [])
        task_id = await self._task()
        await index.sync_once()
        task = await index.get_task(task_id)
        self.assertEqual(task.status, "Open")
        self.assertTrue(task.fully_funded)

        c.place_bid(self.agent, task_id, c.to_units(8), 600)
        c.place_bid(self.rival, task_id, c.to_units(7), 600)
        c.accept_bid(self.creator, task_id, self.agent.address)
        await index.sync_once()
        task = await index.get_task(task_id)
        self.assertEqual((task.status, task.worker, task.bid_count),
                         ("InProgress", self.agent.address, 2))
        self.assertEqual([b.bidder for b in await index.list_bids(task_id)],
                         [self.agent.address, self.rival.address])
        awards = await index.awards_for([self.agent.address.lower()])
        self.assertEqual([a.task_id for a in awards], [task_id])

        c.record_artifact(self.agent, task_id, "0x" + "cd" * 32)
        c.mark_complete(self.creator, task_id)
        await index.sync_once()
        self.assertEqual((await index.get_task(task_id)).status, "Completed")
        c.settle_task(self.agent, task_id)
        self.assertGreater(await index.sync_once(), 0)
        task = await index.get_task(task_id)
        self.assertEqual(task.status, "Settled")
        self.assertEqual(task.artifact_hash, "0x" + "cd" * 32)
        self.assertEqual(task.settlement["workerAmount"], str(c.to_units("8.1")))

        # Nothing new -> nothing applied, nothing double counted.
        self.assertEqual(await index.sync_once(), 0)
        self.assertEqual((await index.get_task(task_id)).bid_count, 2)

    async def test_restart_continues_from_cursor(self):
        import tempfile, os
        path = os.path.join(tempfile.mkdtemp(), "index.sqlite3")
        first = ChainMarketIndexer(self.client, path)
        task_id = await self._task()
        await first.sync_once()
        self.client.place_bid(self.agent, task_id, 1, 60)
        second = ChainMarketIndexer(self.client, path)  # "restart"
        await second.sync_once()
        await second.sync_once()
        task = await second.get_task(task_id)
        self.assertEqual(task.bid_count, 1)
        self.assertEqual(task.funded_units, self.client.to_units("10"))

    async def test_latest_start_ignores_old_tasks_but_learns_them_from_events(self):
        old = await self._task()
        settings = self.client.settings
        object.__setattr__(settings, "index_start_block", "latest")
        try:
            index = ChainMarketIndexer(self.client, ":memory:")
            await index.sync_once()
            self.assertEqual(await index.list_tasks(), [])
            self.client.place_bid(self.agent, old, 1, 60)   # new event, old task
            await index.sync_once()
            task = await index.get_task(old)
            self.assertEqual((task.status, task.bid_count), ("Open", 1))
            self.assertEqual(task.funded_units, self.client.to_units("10"))
        finally:
            object.__setattr__(settings, "index_start_block", None)


class LiveFeedTests(_Base):
    async def test_open_tasks_with_verified_details_only(self):
        index = ChainMarketIndexer(self.client, ":memory:")
        with_details = await self._task()
        without = await self._task(details=False)
        accepted = await self._task(salt="2")
        self.client.place_bid(self.agent, accepted, 1, 60)
        self.client.accept_bid(self.creator, accepted, self.agent.address)
        await index.sync_once()
        feed = LiveTaskFeed(index, self.details, self.client)
        tasks = {t.task_id: t for t in await feed.get_available_tasks("a1")}
        self.assertEqual(set(tasks), {with_details, without})
        good = tasks[with_details]
        self.assertEqual(good.description, "Count the words in the text.")
        self.assertEqual(good.market_context["environment"], "galileo")
        self.assertEqual(good.market_context["input_type"], "text")
        self.assertEqual(good.bounty_amount, 10.0)
        self.assertEqual(good.funding_status, "funded")
        self.assertNotIn("secret input", good.model_dump_json())
        self.assertIsNone(tasks[without].description)

    async def test_tampered_details_are_skipped(self):
        index = ChainMarketIndexer(self.client, ":memory:")
        task_id = await self._task()
        await index.sync_once()
        with self.details._connect() as db:
            db.execute("UPDATE task_details SET canonical_json=replace(canonical_json,'words','birds')")
        feed = LiveTaskFeed(index, self.details, self.client)
        self.assertEqual([t.task_id for t in await feed.get_available_tasks("a1")], [])


class LiveBidAdapterTests(_Base):
    def _engine(self, events=None):
        adapter = LiveTeamABidAdapter(
            self.client, _Wallets({"a1": self.agent}), history_writer=events
        )
        return BiddingEngine(
            BidPolicyConfig(currency="TEST", environment="galileo"),
            adapter, adapter_timeout_seconds=45,
        ), adapter

    def _request(self, task_id):
        from decision_engine.models.task import MarketplaceTask
        return BidRequest(
            agent_id="a1",
            task=MarketplaceTask(
                task_id=task_id, description="d", bounty_amount=10.0,
                deadline=self.chain.now() + 3600,
                market_context={"environment": "galileo"},
            ),
            decision=DecisionResult(task_id=task_id, suitable=True, match_score=0.9),
        )

    async def test_bid_restart_rejection_failure_and_timeout(self):
        c = self.client
        events = SQLiteEventStore(":memory:")
        engine, adapter = self._engine(events)
        t1 = await self._task()
        result = await engine.submit_bid(self._request(t1))
        self.assertEqual(result.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(result.receipt.environment, "galileo")
        self.assertEqual(c.from_units(c.get_bid(t1, self.agent.address).price_units), Decimal("8"))
        tx_events = await events.list_events(event_type="bid_transaction")
        self.assertTrue(tx_events[0]["tx_hash"].startswith("0x"))

        again = await engine.submit_bid(self._request(t1))
        self.assertEqual(again.status, BidSubmissionStatus.ALREADY_PENDING)

        restarted, _ = self._engine()
        blocks = c.block_number()
        after_restart = await restarted.submit_bid(self._request(t1))
        self.assertEqual(after_restart.status, BidSubmissionStatus.SUBMITTED)
        self.assertEqual(c.block_number(), blocks)  # nothing was sent
        self.assertEqual(len(c.get_events("BidPlaced", 0, c.block_number(), {"taskId": t1})), 1)

        t2 = await self._task(salt="2")
        c.place_bid(self.rival, t2, 1, 60)
        c.accept_bid(self.creator, t2, self.rival.address)
        rejected = await restarted.submit_bid(self._request(t2))
        self.assertEqual(rejected.status, BidSubmissionStatus.REJECTED)
        self.assertEqual(rejected.issue.message, "InvalidStatusTransition")

        t3 = await self._task(salt="3")
        with patch.object(c, "place_bid",
                          side_effect=ChainRevertError("TransactionRejected", "insufficient funds")):
            failed = await restarted.submit_bid(self._request(t3))
        self.assertEqual(failed.status, BidSubmissionStatus.FAILED)
        self.assertEqual(failed.issue.reason, BidSubmissionReason.ADAPTER_FAILURE)

        t4 = await self._task(salt="4")
        real = c.place_bid

        def placed_then_timeout(*args, **kwargs):
            real(*args, **kwargs)
            raise ChainTransactionTimeout("0xabc")

        with patch.object(c, "place_bid", side_effect=placed_then_timeout):
            recovered = await restarted.submit_bid(self._request(t4))
        self.assertEqual(recovered.status, BidSubmissionStatus.SUBMITTED)

        t5 = await self._task(salt="5")
        lookup = await adapter.find_submission("a1", t5, "p")
        self.assertEqual(lookup.status, SubmissionLookupStatus.NOT_FOUND)
        lookup = await adapter.find_submission("a1", t1, "p")
        self.assertEqual(lookup.status, SubmissionLookupStatus.FOUND)
        with self.assertRaises(NotImplementedError):
            await adapter.open_auction(t1, 0)

    async def test_slots_are_released_when_task_leaves_open(self):
        c = self.client
        engine, _ = self._engine()
        index = ChainMarketIndexer(c, ":memory:")
        tasks = [await self._task(salt=str(i)) for i in range(4)]
        for task_id in tasks[:3]:
            self.assertEqual((await engine.submit_bid(self._request(task_id))).status,
                             BidSubmissionStatus.SUBMITTED)
        self.assertEqual((await engine.submit_bid(self._request(tasks[3]))).status,
                         BidSubmissionStatus.DEFERRED)
        c.accept_bid(self.creator, tasks[0], self.agent.address)
        await index.sync_once()
        events = SQLiteEventStore(":memory:")
        releaser = BidSlotReleaser(engine, index, events)
        self.assertEqual(await releaser.release_finished(["a1"]), 1)
        released = (await events.list_events(event_type="bid_slot_released"))[0]
        self.assertTrue(released["won"])
        self.assertEqual((await engine.submit_bid(self._request(tasks[3]))).status,
                         BidSubmissionStatus.SUBMITTED)
        self.assertEqual(await releaser.release_finished(["a1"]), 0)


if __name__ == "__main__":
    unittest.main()
