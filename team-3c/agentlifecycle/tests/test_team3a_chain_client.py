"""TeamAChainClient against Team 3A's REAL contract code on a local chain.

Proves the full Team 3A lifecycle Team 3C relies on:
createTask -> approve+deposit -> placeBid -> acceptBid -> recordArtifact ->
markComplete -> settleTask, plus the refusals we must handle.
"""

import asyncio
import unittest

from chain.client import ZERO_BYTES32, normalize_bytes32
from unittest.mock import patch

from web3.exceptions import TimeExhausted, Web3RPCError

from chain.errors import ChainRevertError, ChainTransactionTimeout
from tests.local_chain import LocalTeamAChain

DESCRIPTION_HASH = "0x" + "ab" * 32


class TeamAChainLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chain = LocalTeamAChain()
        cls.client = cls.chain.client
        cls.creator = cls.chain.wallet(0)
        cls.agent = cls.chain.wallet(1, test_tokens=0)
        cls.rival = cls.chain.wallet(2, test_tokens=0)

    def _new_task(self, bounty="100", fund=True):
        c = self.client
        _, task_id = c.create_task(
            self.creator, DESCRIPTION_HASH, self.chain.now() + 3600, c.to_units(bounty)
        )
        if fund:
            c.approve_escrow(self.creator, c.to_units(bounty))
            c.deposit(self.creator, task_id, c.to_units(bounty))
        return task_id

    def test_full_lifecycle_pays_worker(self):
        c = self.client
        task_id = self._new_task()
        task = c.get_task(task_id)
        self.assertEqual(task.status, "Open")
        self.assertEqual(task.description_hash, DESCRIPTION_HASH)
        self.assertEqual(c.from_units(c.escrow_balance(task_id)), 100)

        bid = c.place_bid(self.agent, task_id, c.to_units("80"), 600)
        self.assertEqual(bid.first("BidPlaced").args["bidder"], self.agent.address)
        stored = c.get_bid(task_id, self.agent.address)
        self.assertEqual(stored.price_units, c.to_units("80"))
        self.assertEqual(stored.capability_proof_hash, ZERO_BYTES32)

        accepted = c.accept_bid(self.creator, task_id, self.agent.address)
        self.assertEqual(accepted.first("BidAccepted").args["worker"], self.agent.address)
        self.assertEqual(c.get_task(task_id).status, "InProgress")
        self.assertEqual(c.task_worker(task_id), self.agent.address)

        c.record_artifact(self.agent, task_id, "0x" + "cd" * 32)
        self.assertEqual(c.artifact_hash(task_id), "0x" + "cd" * 32)

        before = c.token_balance(self.agent.address)
        c.mark_complete(self.creator, task_id)
        settled = c.settle_task(self.agent, task_id).first("TaskSettled")
        self.assertEqual(c.get_task(task_id).status, "Settled")
        # 81% to the worker. With nobody staking, the 9% staker share goes
        # to the treasury (Team 3A SettlementContract rule).
        self.assertEqual(settled.args["workerAmount"], c.to_units("81"))
        self.assertEqual(c.token_balance(self.agent.address) - before, c.to_units("81"))

    def test_refusals_have_readable_names(self):
        c = self.client
        task_id = self._new_task()
        c.place_bid(self.agent, task_id, 1, 60)
        cases = [
            ("BidAlreadyExists", lambda: c.place_bid(self.agent, task_id, 1, 60)),
            ("NotTaskCreator", lambda: c.accept_bid(self.agent, task_id, self.agent.address)),
            ("BidNotFound", lambda: c.accept_bid(self.creator, task_id, self.rival.address)),
            ("NoWorkerAssigned", lambda: c.settle_task(self.agent, task_id)),
            ("NotAuthorizedRecorder", lambda: c.record_artifact(self.rival, task_id, "x")),
        ]
        for expected, action in cases:
            with self.subTest(expected=expected):
                with self.assertRaises(ChainRevertError) as caught:
                    action()
                self.assertEqual(caught.exception.error_name, expected)

    def test_bid_on_accepted_task_is_refused(self):
        c = self.client
        task_id = self._new_task()
        c.place_bid(self.agent, task_id, 1, 60)
        c.accept_bid(self.creator, task_id, self.agent.address)
        with self.assertRaises(ChainRevertError) as caught:
            c.place_bid(self.rival, task_id, 1, 60)
        self.assertEqual(caught.exception.error_name, "InvalidStatusTransition")

    def test_events_are_read_in_chunks_and_filtered(self):
        c = self.client
        task_id = self._new_task()
        c.place_bid(self.agent, task_id, 1, 60)
        c.place_bid(self.rival, task_id, 2, 60)
        head = c.block_number()
        self.assertGreater(head, c.settings.log_chunk_blocks)  # really chunked
        bids = c.get_events("BidPlaced", 0, head, {"taskId": task_id})
        self.assertEqual([e.args["bidder"] for e in bids],
                         [self.agent.address, self.rival.address])
        self.assertEqual(len({e.key for e in bids}), 2)
        created = c.get_events("TaskCreated", 0, head)
        self.assertIn(task_id, [e.args["taskId"] for e in created])

    def test_market_events_reads_all_contracts_in_one_pass(self):
        c = self.client
        start = c.block_number() + 1
        task_id = self._new_task()                     # TaskCreated + TaskFunded
        c.place_bid(self.agent, task_id, 1, 60)         # BidPlaced
        c.accept_bid(self.creator, task_id, self.agent.address)  # BidAccepted
        c.mark_complete(self.creator, task_id)          # TaskCompleted
        c.settle_task(self.agent, task_id)              # TaskSettled
        events = c.get_market_events(start, c.block_number())
        names = [e.name for e in events if e.args.get("taskId") == task_id]
        self.assertEqual(names, ["TaskCreated", "TaskFunded", "BidPlaced",
                                 "BidAccepted", "TaskCompleted", "TaskSettled"])
        settled = events[-1]
        self.assertEqual(settled.args["worker"], self.agent.address)

    def test_node_refusal_is_certain_and_timeout_is_uncertain(self):
        c = self.client
        task_id = self._new_task(fund=False)
        # Node answers "insufficient funds" -> certain refusal, nothing sent.
        with patch.object(c.w3.eth, "send_raw_transaction",
                          side_effect=Web3RPCError("insufficient funds for gas")):
            with self.assertRaises(ChainRevertError) as caught:
                c.place_bid(self.rival, task_id, 1, 60)
        self.assertEqual(caught.exception.error_name, "TransactionRejected")
        self.assertFalse(caught.exception.outcome_uncertain)
        # Sent but no receipt in time -> outcome unknown (look it up later).
        with patch.object(c.w3.eth, "wait_for_transaction_receipt",
                          side_effect=TimeExhausted("slow")):
            with self.assertRaises(ChainTransactionTimeout) as timeout:
                c.place_bid(self.rival, task_id, 1, 60)
        self.assertTrue(timeout.exception.outcome_uncertain)
        # ...and the bid really happened, which getBid shows.
        self.assertIsNotNone(c.get_bid(task_id, self.rival.address))

    def test_async_helper_and_units(self):
        c = self.client
        task_id = self._new_task(fund=False)
        task = asyncio.run(c.aio.get_task(task_id))
        self.assertEqual(task.task_id, task_id)
        self.assertEqual(c.to_units("1.5"), 15 * 10**17)
        self.assertEqual(c.from_units(15 * 10**17), c.from_units(c.to_units("1.5")))
        with self.assertRaises(ValueError):
            c.to_units("0.0000000000000000001")  # more than 18 decimals
        self.assertIsNone(c.get_task("0x" + "99" * 32))
        self.assertEqual(normalize_bytes32(bytes.fromhex("ab" * 32)), DESCRIPTION_HASH)


if __name__ == "__main__":
    unittest.main()
