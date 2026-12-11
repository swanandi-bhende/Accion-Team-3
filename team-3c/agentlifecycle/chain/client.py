"""TeamAChainClient: the ONE place where Team 3C talks to Team 3A's contracts.

Everything here is synchronous web3.py. From async code, use the ``aio``
helper so the event loop is never blocked::

    task = await client.aio.get_task(task_id)
    result = await client.aio.place_bid(wallet, task_id, price_units, 3600)

Function names mirror Team 3A's Solidity functions (team-3a/contracts):

    TaskManager:   createTask, placeBid, acceptBid, recordArtifact,
                   markComplete, getTask, getBid, taskWorker, artifactHash
    EscrowContract: deposit, getBalance
    SettlementContract: settleTask
    Token (ERC-20): approve, allowance, balanceOf

Money: on chain, amounts are whole numbers in the token's smallest unit
("units", 18 decimals for TEST). Use ``to_units`` / ``from_units`` to convert
to and from human amounts (Decimal). Never use float for money on chain.
"""

from __future__ import annotations

import ast
import asyncio
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable

from eth_utils import keccak
from web3 import Web3
from web3.exceptions import (
    ContractCustomError,
    ContractLogicError,
    TimeExhausted,
    TransactionNotFound,
    Web3RPCError,
)
from web3.logs import DISCARD

from .errors import (
    ChainConnectionError,
    ChainRevertError,
    ChainTransactionTimeout,
)
from .settings import ChainSettings, load_abi

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
ZERO_BYTES32 = "0x" + "00" * 32
TASK_STATUSES = ("Open", "InProgress", "Completed", "Settled")

# Events Team 3C reads, and the contract that emits each one.
EVENT_SOURCES = {
    "TaskCreated": "TaskManager",
    "BidPlaced": "TaskManager",
    "BidAccepted": "TaskManager",
    "TaskCompleted": "TaskManager",
    "ProofSubmitted": "TaskManager",
    "ArtifactRecorded": "TaskManager",
    "TaskFunded": "EscrowContract",
    "TaskSettled": "SettlementContract",
}


def normalize_bytes32(value: Any) -> str:
    """Any bytes32 form -> lowercase '0x' + 64 hex characters."""
    if isinstance(value, (bytes, bytearray)):
        text = bytes(value).hex()
    else:
        text = str(value).lower().removeprefix("0x")
    if len(text) != 64 or any(c not in "0123456789abcdef" for c in text):
        raise ValueError(f"Not a bytes32 value: {value!r}")
    return "0x" + text


def _event_signature(abi: dict) -> str:
    """e.g. BidAccepted(bytes32,address) - the text whose keccak is topic 0."""
    types = ",".join(item["type"] for item in abi.get("inputs", []))
    return f"{abi['name']}({types})"


def _rpc_message(exc: Exception) -> str:
    """The node's error text, without request details."""
    message = getattr(exc, "message", None) or str(exc)
    return str(message)[:300]


def _hex0x(value: Any) -> str:
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value).hex()
    text = str(value)
    return text if text.startswith("0x") else "0x" + text


@dataclass(frozen=True)
class ChainTask:
    task_id: str
    creator: str
    description_hash: str
    deadline: int
    bounty_units: int
    status: str  # Open | InProgress | Completed | Settled


@dataclass(frozen=True)
class ChainBid:
    task_id: str
    bidder: str
    price_units: int
    eta_seconds: int
    capability_proof_hash: str


@dataclass(frozen=True)
class ChainEvent:
    name: str
    args: dict[str, Any]
    block_number: int
    tx_hash: str
    log_index: int

    @property
    def key(self) -> str:
        """Unique, re-org-safe identity (Team 3A HANDOFF §9)."""
        return f"{self.tx_hash}:{self.log_index}"


@dataclass(frozen=True)
class TxResult:
    tx_hash: str
    block_number: int
    events: list[ChainEvent] = field(default_factory=list)

    def first(self, name: str) -> ChainEvent | None:
        return next((e for e in self.events if e.name == name), None)


class _Async:
    """``client.aio.<method>(...)`` runs the sync method in a worker thread."""

    def __init__(self, client: "TeamAChainClient") -> None:
        self._client = client

    def __getattr__(self, name: str) -> Callable[..., Any]:
        method = getattr(self._client, name)

        async def call(*args: Any, **kwargs: Any) -> Any:
            return await asyncio.to_thread(method, *args, **kwargs)

        return call


class TeamAChainClient:
    def __init__(self, web3: Web3, settings: ChainSettings) -> None:
        self.w3 = web3
        self.settings = settings
        self.contracts = {
            name: web3.eth.contract(
                address=Web3.to_checksum_address(settings.address(name)),
                abi=load_abi(name),
            )
            for name in ("TaskManager", "EscrowContract", "SettlementContract", "Token")
        }
        self._error_selectors = self._build_error_selectors()
        self.aio = _Async(self)

    @classmethod
    def from_settings(cls, settings: ChainSettings) -> "TeamAChainClient":
        provider = Web3.HTTPProvider(
            settings.rpc_url,
            request_kwargs={"timeout": settings.rpc_timeout_seconds},
        )
        return cls(Web3(provider), settings)

    # ------------------------------------------------------------------ basics
    def is_connected(self) -> bool:
        try:
            return bool(self.w3.is_connected())
        except Exception:
            return False

    def block_number(self) -> int:
        return self._rpc(lambda: int(self.w3.eth.block_number))

    def safe_head(self) -> int:
        """Newest block we act on: latest minus the confirmation count."""
        return max(0, self.block_number() - self.settings.confirmations)

    def to_units(self, amount: Decimal | str | int) -> int:
        value = Decimal(str(amount)) * (Decimal(10) ** self.settings.token_decimals)
        if value != value.to_integral_value():
            raise ValueError(f"{amount} has more than {self.settings.token_decimals} decimals")
        return int(value)

    def from_units(self, units: int) -> Decimal:
        return Decimal(int(units)) / (Decimal(10) ** self.settings.token_decimals)

    # ------------------------------------------------------------------- reads
    def get_task(self, task_id: str) -> ChainTask | None:
        tid = normalize_bytes32(task_id)
        raw = self._call(self.contracts["TaskManager"].functions.getTask(tid))
        creator = raw[0]
        if int(creator, 16) == 0:
            return None
        return ChainTask(
            task_id=tid,
            creator=Web3.to_checksum_address(creator),
            description_hash=normalize_bytes32(raw[1]),
            deadline=int(raw[2]),
            bounty_units=int(raw[3]),
            status=TASK_STATUSES[int(raw[4])],
        )

    def get_bid(self, task_id: str, bidder: str) -> ChainBid | None:
        tid = normalize_bytes32(task_id)
        raw = self._call(
            self.contracts["TaskManager"].functions.getBid(
                tid, Web3.to_checksum_address(bidder)
            )
        )
        if not raw[3]:  # Bid.exists
            return None
        return ChainBid(
            task_id=tid,
            bidder=Web3.to_checksum_address(bidder),
            price_units=int(raw[0]),
            eta_seconds=int(raw[1]),
            capability_proof_hash=normalize_bytes32(raw[2]),
        )

    def task_worker(self, task_id: str) -> str | None:
        worker = self._call(
            self.contracts["TaskManager"].functions.taskWorker(normalize_bytes32(task_id))
        )
        return None if int(worker, 16) == 0 else Web3.to_checksum_address(worker)

    def artifact_hash(self, task_id: str) -> str | None:
        value = self._call(
            self.contracts["TaskManager"].functions.artifactHash(normalize_bytes32(task_id))
        )
        return value or None

    def escrow_balance(self, task_id: str) -> int:
        return int(self._call(
            self.contracts["EscrowContract"].functions.getBalance(normalize_bytes32(task_id))
        ))

    def token_balance(self, address: str) -> int:
        return int(self._call(
            self.contracts["Token"].functions.balanceOf(Web3.to_checksum_address(address))
        ))

    def native_balance(self, address: str) -> int:
        return self._rpc(
            lambda: int(self.w3.eth.get_balance(Web3.to_checksum_address(address)))
        )

    def allowance(self, owner: str, spender: str | None = None) -> int:
        spender = spender or self.settings.address("EscrowContract")
        return int(self._call(
            self.contracts["Token"].functions.allowance(
                Web3.to_checksum_address(owner), Web3.to_checksum_address(spender)
            )
        ))

    # ------------------------------------------------------------------ writes
    def create_task(
        self, wallet: Any, description_hash: str, deadline: int, bounty_units: int
    ) -> tuple[TxResult, str]:
        """Creator only. Returns (receipt, task_id read from TaskCreated)."""
        result = self._send(
            wallet,
            self.contracts["TaskManager"].functions.createTask(
                normalize_bytes32(description_hash), int(deadline), int(bounty_units)
            ),
        )
        created = result.first("TaskCreated")
        if created is None:
            raise ChainRevertError("MissingTaskCreatedEvent", result.tx_hash)
        return result, created.args["taskId"]

    def approve_escrow(self, wallet: Any, amount_units: int) -> TxResult:
        """Creator only. Lets EscrowContract pull ``amount_units`` of TEST."""
        return self._send(
            wallet,
            self.contracts["Token"].functions.approve(
                Web3.to_checksum_address(self.settings.address("EscrowContract")),
                int(amount_units),
            ),
        )

    def deposit(self, wallet: Any, task_id: str, amount_units: int) -> TxResult:
        """Creator only (after approve_escrow). Funds the bounty."""
        return self._send(
            wallet,
            self.contracts["EscrowContract"].functions.deposit(
                normalize_bytes32(task_id), int(amount_units)
            ),
        )

    def place_bid(
        self,
        wallet: Any,
        task_id: str,
        price_units: int,
        eta_seconds: int,
        capability_proof_hash: str = ZERO_BYTES32,
    ) -> TxResult:
        """Agent. One bid per (task, wallet); a second one reverts
        BidAlreadyExists. bytes32(0) proof hash is allowed (Team 3A)."""
        return self._send(
            wallet,
            self.contracts["TaskManager"].functions.placeBid(
                normalize_bytes32(task_id),
                int(price_units),
                int(eta_seconds),
                normalize_bytes32(capability_proof_hash),
            ),
        )

    def accept_bid(self, wallet: Any, task_id: str, bidder: str) -> TxResult:
        """Creator only. The bidder becomes the task's worker (InProgress)."""
        return self._send(
            wallet,
            self.contracts["TaskManager"].functions.acceptBid(
                normalize_bytes32(task_id), Web3.to_checksum_address(bidder)
            ),
        )

    def record_artifact(self, wallet: Any, task_id: str, content_hash: str) -> TxResult:
        """Accepted worker (or creator/prover). Anchors the result's hash."""
        return self._send(
            wallet,
            self.contracts["TaskManager"].functions.recordArtifact(
                normalize_bytes32(task_id), str(content_hash)
            ),
        )

    def mark_complete(self, wallet: Any, task_id: str) -> TxResult:
        """Creator only. Manual completion (Team 3A's fallback when no
        Team 3B proof is submitted). Moves the task to Completed."""
        return self._send(
            wallet,
            self.contracts["TaskManager"].functions.markComplete(normalize_bytes32(task_id)),
        )

    def settle_task(self, wallet: Any, task_id: str) -> TxResult:
        """Anyone. Pays 81/9/10 once the task is Completed, funded to at
        least the bounty, and has a worker. A second call reverts."""
        return self._send(
            wallet,
            self.contracts["SettlementContract"].functions.settleTask(
                normalize_bytes32(task_id)
            ),
        )

    # -------------------------------------------------------------------- logs
    def get_events(
        self,
        event_name: str,
        from_block: int,
        to_block: int,
        argument_filters: dict[str, Any] | None = None,
    ) -> list[ChainEvent]:
        """Read one event type in chunks of ``log_chunk_blocks`` blocks."""
        source = EVENT_SOURCES.get(event_name)
        if source is None:
            raise ValueError(f"Unknown event {event_name!r}")
        event = getattr(self.contracts[source].events, event_name)
        found: list[ChainEvent] = []
        start = max(int(from_block), 0)
        while start <= to_block:
            end = min(start + self.settings.log_chunk_blocks - 1, int(to_block))
            logs = self._rpc(lambda: event.get_logs(
                from_block=start, to_block=end, argument_filters=argument_filters
            ))
            found.extend(self._to_event(log) for log in logs)
            start = end + 1
        found.sort(key=lambda e: (e.block_number, e.log_index))
        return found

    def get_market_events(self, from_block: int, to_block: int) -> list[ChainEvent]:
        """ALL Team 3C-relevant events (EVENT_SOURCES) from TaskManager,
        EscrowContract and SettlementContract, in block/log order.

        One eth_getLogs request per chunk of ``log_chunk_blocks`` blocks for
        all three contracts together (7x fewer requests than get_events per
        event type). This is what the market indexer should call.
        """
        addresses = [
            self.contracts[name].address
            for name in ("TaskManager", "EscrowContract", "SettlementContract")
        ]
        decoders: dict[str, Any] = {}
        for name, source in EVENT_SOURCES.items():
            event = getattr(self.contracts[source].events, name)()
            topic = _hex0x(self.w3.keccak(text=_event_signature(event.abi)))
            decoders[(self.contracts[source].address.lower(), topic.lower())] = event
        found: list[ChainEvent] = []
        start = max(int(from_block), 0)
        while start <= to_block:
            end = min(start + self.settings.log_chunk_blocks - 1, int(to_block))
            logs = self._rpc(lambda: self.w3.eth.get_logs({
                "fromBlock": start, "toBlock": end, "address": addresses,
            }))
            for log in logs:
                topics = log.get("topics") or []
                if not topics:
                    continue
                key = (str(log["address"]).lower(), _hex0x(topics[0]).lower())
                event = decoders.get(key)
                if event is not None:
                    found.append(self._to_event(event.process_log(log)))
            start = end + 1
        found.sort(key=lambda e: (e.block_number, e.log_index))
        return found

    # --------------------------------------------------------------- internals
    def _to_event(self, log: Any) -> ChainEvent:
        args = {}
        for key, value in dict(log["args"]).items():
            if isinstance(value, (bytes, bytearray)) and len(value) == 32:
                value = normalize_bytes32(value)
            elif isinstance(value, str) and value.startswith("0x") and len(value) == 42:
                value = Web3.to_checksum_address(value)
            args[key] = value
        return ChainEvent(
            name=log["event"],
            args=args,
            block_number=int(log["blockNumber"]),
            tx_hash=_hex0x(log["transactionHash"]),
            log_index=int(log["logIndex"]),
        )

    def _build_error_selectors(self) -> dict[str, str]:
        selectors: dict[str, str] = {}
        for contract in self.contracts.values():
            for item in contract.abi:
                if item.get("type") != "error":
                    continue
                signature = f"{item['name']}({','.join(i['type'] for i in item.get('inputs', []))})"
                selectors["0x" + keccak(text=signature)[:4].hex()] = item["name"]
        return selectors

    def _decode_revert(self, exc: Exception) -> ChainRevertError:
        candidates: list[str] = []
        data = getattr(exc, "data", None)
        for value in (data, *getattr(exc, "args", ())):
            if isinstance(value, (bytes, bytearray)):
                candidates.append("0x" + bytes(value).hex())
            elif isinstance(value, str):
                candidates.append(value)
                # eth-tester style: "execution reverted: b'\\x81\\xc8...'"
                if "b'" in value or 'b"' in value:
                    try:
                        start = value.index("b'") if "b'" in value else value.index('b"')
                        raw = ast.literal_eval(value[start:])
                        if isinstance(raw, bytes):
                            candidates.append("0x" + raw.hex())
                    except (ValueError, SyntaxError):
                        pass
        for text in candidates:
            for selector, name in self._error_selectors.items():
                if text.lower().startswith(selector) or selector in text.lower():
                    return ChainRevertError(name)
        message = str(exc)
        # require("...") reasons, e.g. "EscrowContract: task does not exist"
        match = re.search(r"revert(?:ed)?:?\s*(.*)", message, re.IGNORECASE | re.DOTALL)
        reason = (match.group(1) if match else message).strip(" :'\"")
        return ChainRevertError("Reverted", reason or message)

    def _rpc(self, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except (ContractCustomError, ContractLogicError) as exc:
            raise self._decode_revert(exc) from exc
        except Web3RPCError as exc:
            # The node answered with an error (e.g. log range too large, rate
            # limit) - nothing was sent, so trying again later is safe.
            raise ChainConnectionError(f"RPC error: {_rpc_message(exc)}") from exc
        except (ConnectionError, TimeoutError, OSError) as exc:
            raise ChainConnectionError(f"RPC unreachable: {type(exc).__name__}") from exc
        except Exception as exc:
            if type(exc).__module__.startswith("requests"):
                raise ChainConnectionError(f"RPC unreachable: {type(exc).__name__}") from exc
            if type(exc).__name__ == "TransactionFailed":  # local test chain
                raise self._decode_revert(exc) from exc
            raise

    def _call(self, fn_call: Any) -> Any:
        return self._rpc(lambda: fn_call.call())

    _MIN_PRIO_RE = re.compile(r"minimum required priority fee\s+(\d+)", re.IGNORECASE)

    def _live_eip1559_fees(self, buffer_bps: int = 11000) -> tuple[int, int] | None:
        try:
            latest = self._rpc(lambda: self.w3.eth.get_block("latest"))
            base_fee = int(latest.get("baseFeePerGas") or 0)
            gas_price = int(self._rpc(lambda: self.w3.eth.gas_price))
        except Exception:
            return None
        try:
            rpc_priority = int(self._rpc(lambda: self.w3.eth.max_priority_fee))
        except Exception:
            rpc_priority = max(0, gas_price - base_fee)
        raw_priority = max(rpc_priority, max(0, gas_price - base_fee))
        priority = max(1, (raw_priority * buffer_bps) // 10000)
        max_fee = max(base_fee * 2 + priority, (gas_price * buffer_bps) // 10000)
        return priority, max_fee

    def _send(self, wallet: Any, fn_call: Any) -> TxResult:
        """Estimate (reverts surface here, before any gas is spent), sign with
        the wallet, send with live EIP-1559 fees + 30s same-nonce RBF (+30% bump),
        and wait for the receipt. One transaction at a time per wallet."""
        with wallet.nonce_lock:
            gas = self._rpc(lambda: fn_call.estimate_gas({"from": wallet.address}))
            nonce = self._rpc(
                lambda: self.w3.eth.get_transaction_count(wallet.address, "latest")
            )
            fees = self._live_eip1559_fees()
            priority, max_fee = fees if fees is not None else (None, None)
            wait_s = min(30.0, float(self.settings.tx_timeout_seconds))
            max_attempts = 5
            bump_percent = 30
            tx_hash: str | None = None
            receipt = None

            for attempt in range(1, max_attempts + 1):
                tx_params: dict[str, Any] = {
                    "from": wallet.address,
                    "nonce": nonce,
                    "chainId": self.settings.chain_id,
                    "gas": int(gas * self.settings.gas_multiplier) + 1,
                }
                if priority is not None and max_fee is not None:
                    tx_params["maxPriorityFeePerGas"] = priority
                    tx_params["maxFeePerGas"] = max_fee
                transaction = self._rpc(lambda: fn_call.build_transaction(tx_params))
                if isinstance(transaction, dict) and priority is not None and max_fee is not None:
                    transaction.pop("gasPrice", None)
                raw = wallet.sign_transaction(transaction)
                try:
                    tx_hash = _hex0x(self.w3.eth.send_raw_transaction(raw))
                except (Web3RPCError, ValueError) as exc:
                    msg = _rpc_message(exc)
                    m = self._MIN_PRIO_RE.search(msg)
                    if m and attempt < max_attempts:
                        min_wei = int(m.group(1))
                        base_p = priority or min_wei
                        priority = max(int(min_wei * 1.15), int(base_p * (100 + bump_percent) / 100))
                        max_fee = max(max_fee or 0, priority + max(1_000_000_000, priority // 10))
                        continue
                    if "replacement transaction underpriced" in msg.lower() and attempt < max_attempts:
                        base_p = priority or 2_200_000_000_000
                        priority = int(base_p * (100 + bump_percent) / 100)
                        max_fee = max(int((max_fee or base_p) * (100 + bump_percent) / 100), priority + 1_000_000_000)
                        continue
                    if "already known" not in msg.lower():
                        # The node ANSWERED with a refusal (e.g. insufficient funds for
                        # gas, nonce too low): certain, nothing was accepted.
                        raise ChainRevertError("TransactionRejected", msg) from exc
                    tx_hash = tx_hash or _hex0x(Web3.keccak(raw))
                except Exception as exc:
                    # We may or may not have delivered it: outcome unknown.
                    raise ChainTransactionTimeout(
                        _hex0x(Web3.keccak(raw)),
                        f"Send failed after signing ({type(exc).__name__}); outcome unknown",
                    ) from exc

                try:
                    receipt = self.w3.eth.wait_for_transaction_receipt(
                        tx_hash, timeout=wait_s
                    )
                    break
                except (TimeExhausted, TransactionNotFound) as exc:
                    if attempt == max_attempts:
                        raise ChainTransactionTimeout(tx_hash) from exc
                    live = self._live_eip1559_fees()
                    live_p, live_m = live if live is not None else (0, 0)
                    priority = max(live_p, int((priority or 1) * (100 + bump_percent) / 100))
                    max_fee = max(live_m, int((max_fee or 1) * (100 + bump_percent) / 100), priority + 1_000_000_000)
                    time.sleep(1)
                except Exception as exc:
                    raise ChainTransactionTimeout(
                        tx_hash, f"Receipt check failed ({type(exc).__name__}); outcome unknown"
                    ) from exc

            if receipt is None or tx_hash is None:
                raise ChainTransactionTimeout(tx_hash or "")
        if int(receipt["status"]) != 1:
            raise ChainRevertError("TransactionReverted", tx_hash)
        return TxResult(
            tx_hash=tx_hash,
            block_number=int(receipt["blockNumber"]),
            events=self._receipt_events(receipt),
        )

    def _receipt_events(self, receipt: Any) -> list[ChainEvent]:
        events: list[ChainEvent] = []
        for name, source in EVENT_SOURCES.items():
            event = getattr(self.contracts[source].events, name)
            for log in event().process_receipt(receipt, errors=DISCARD):
                events.append(self._to_event(log))
        events.sort(key=lambda e: e.log_index)
        return events
