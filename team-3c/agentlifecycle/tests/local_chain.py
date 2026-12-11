"""A private, in-process blockchain with Team 3A's REAL contracts (tests only).

Uses eth-tester (py-evm), so tests run offline, cost no gas, and need no
Hardhat/Node. The contracts are deployed and wired exactly like
team-3a/deploy/deploy.ts: Token, Escrow, Staking, Identity, TaskManager,
Settlement, then the four one-time setters.

Usage in a test::

    chain = LocalTeamAChain()
    client = chain.client          # a TeamAChainClient pointed at it
    creator = chain.wallet(0)      # funded LocalWallet with TEST tokens
    agent = chain.wallet(1)

Nothing here is ever used outside tests. Real runs use Team 3A's Galileo
deployment through chain.settings.load_chain_settings().
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from eth_tester import EthereumTester, PyEVMBackend
from web3 import EthereumTesterProvider, Web3

from chain.client import TeamAChainClient
from chain.settings import ChainSettings
from wallet.local_wallet import LocalWallet

BUILD = json.loads(
    (Path(__file__).parent / "fixtures" / "team3a_local_build.json").read_text()
)["contracts"]

# Deterministic test keys (public knowledge; NEVER use on a real network).
TEST_KEYS = [
    "0x" + format(i, "064x") for i in range(1, 7)
]


class _SerializedTesterProvider(EthereumTesterProvider):
    """eth-tester is not thread-safe; the service calls it from worker
    threads (client.aio). One request at a time, like a real node."""

    _lock = threading.RLock()

    def make_request(self, method, params):
        with self._lock:
            return super().make_request(method, params)


class LocalTeamAChain:
    def __init__(self, *, confirmations: int = 0, log_chunk_blocks: int = 5) -> None:
        backend = PyEVMBackend(
            genesis_parameters=PyEVMBackend.generate_genesis_params(
                overrides={"gas_limit": 30_000_000}
            )
        )
        self.tester = EthereumTester(backend)
        self.w3 = Web3(_SerializedTesterProvider(self.tester))
        deployer = self.w3.eth.accounts[0]
        self.deployer = deployer

        token = self._deploy("TestERC20", "Test Token", "TEST", 10_000_000 * 10**18)
        escrow = self._deploy("EscrowContract", token.address)
        staking = self._deploy("StakingContract", token.address)
        identity = self._deploy("IdentityContract")
        task_manager = self._deploy("TaskManager")
        treasury = self.w3.eth.accounts[9]
        settlement = self._deploy(
            "SettlementContract", escrow.address, staking.address,
            task_manager.address, treasury,
        )
        for call in (
            escrow.functions.setSettlementContract(settlement.address),
            escrow.functions.setTaskManagerContract(task_manager.address),
            staking.functions.setSettlementContract(settlement.address),
            task_manager.functions.setSettlementContract(settlement.address),
        ):
            self._transact(call)
        self.token = token
        self.task_manager = task_manager
        self.treasury = treasury

        self.settings = ChainSettings(
            rpc_url="local-eth-tester",
            chain_id=int(self.w3.eth.chain_id),
            addresses={
                "TaskManager": task_manager.address,
                "EscrowContract": escrow.address,
                "SettlementContract": settlement.address,
                "StakingContract": staking.address,
                "IdentityContract": identity.address,
                "Token": token.address,
                "Treasury": treasury,
            },
            start_block=0,
            token_decimals=18,
            token_symbol="TEST",
            confirmations=confirmations,
            log_chunk_blocks=log_chunk_blocks,
            tx_timeout_seconds=10,
            environment="local-test-chain",
        )
        self.client = TeamAChainClient(self.w3, self.settings)
        self._wallets: dict[int, LocalWallet] = {}

    def _deploy(self, name: str, *args):
        spec = BUILD[name]
        factory = self.w3.eth.contract(abi=spec["abi"], bytecode=spec["bytecode"])
        tx_hash = factory.constructor(*args).transact({"from": self.w3.eth.accounts[0]})
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
        return self.w3.eth.contract(address=receipt["contractAddress"], abi=spec["abi"])

    def _transact(self, call):
        tx_hash = call.transact({"from": self.deployer})
        return self.w3.eth.wait_for_transaction_receipt(tx_hash)

    def wallet(self, index: int, *, test_tokens: int = 1_000) -> LocalWallet:
        """A LocalWallet with native gas and ``test_tokens`` TEST (whole tokens)."""
        if index not in self._wallets:
            wallet = LocalWallet(TEST_KEYS[index], label=f"test-wallet-{index}")
            self.w3.eth.send_transaction({
                "from": self.deployer, "to": wallet.address, "value": 10 * 10**18,
            })
            if test_tokens:
                self._transact(
                    self.token.functions.transfer(wallet.address, test_tokens * 10**18)
                )
            self._wallets[index] = wallet
        return self._wallets[index]

    def mine(self, blocks: int = 1) -> None:
        with _SerializedTesterProvider._lock:
            self.tester.mine_blocks(blocks)

    def set_time(self, timestamp: int) -> None:
        self.tester.time_travel(timestamp)

    def now(self) -> int:
        return int(self.w3.eth.get_block("latest")["timestamp"])
