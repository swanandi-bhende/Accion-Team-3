"""Reusable Galileo EIP-1559 transaction helper with automatic Replace-By-Fee (RBF).

Why this exists:
    0G Galileo testnet's minimum required priority fee fluctuates dynamically
    (observed jumping from 100 Gwei to 1000+ Gwei on the same day). Hardcoding
    gas tips causes transactions to sit pending on one RPC node without being
    gossiped or mined by validators.

Usage (Team 3a / 3b / 3c):
    from scripts.galileo_tx import send_tx_with_rbf, get_live_eip1559_fees

    receipt = send_tx_with_rbf(w3, account, contract.functions.placeBid(...).build_transaction({"from": account.address}))
"""
from __future__ import annotations

import re
import time
from typing import Any

from web3 import Web3
from web3.exceptions import TimeExhausted

GALILEO_RPC_URL = "https://evmrpc-testnet.0g.ai"
GALILEO_CHAIN_ID = 16602

_MIN_PRIO_RE = re.compile(r"minimum required priority fee\s+(\d+)", re.IGNORECASE)


def get_live_eip1559_fees(w3: Web3, buffer_bps: int = 11000) -> tuple[int, int]:
    """Queries live EIP-1559 fees from `w3` and applies a safety buffer (default +10%).

    Returns:
        (max_priority_fee_per_gas_wei, max_fee_per_gas_wei)
    """
    latest = w3.eth.get_block("latest")
    base_fee = int(latest.get("baseFeePerGas") or 0)
    gas_price = int(w3.eth.gas_price)
    try:
        rpc_priority = int(w3.eth.max_priority_fee)
    except Exception:
        rpc_priority = max(0, gas_price - base_fee)

    raw_priority = max(rpc_priority, max(0, gas_price - base_fee))
    priority = max(1, (raw_priority * buffer_bps) // 10000)
    max_fee = base_fee * 2 + priority
    buffered_gas_price = (gas_price * buffer_bps) // 10000
    if max_fee < buffered_gas_price:
        max_fee = buffered_gas_price
    return priority, max_fee


def send_tx_with_rbf(
    w3: Web3,
    account: Any,
    tx: dict[str, Any],
    *,
    wait_timeout: int = 30,
    max_attempts: int = 3,
    bump_percent: int = 30,
    gas_buffer_pct: int = 25,
) -> dict[str, Any]:
    """Signs, submits, and confirms an EIP-1559 transaction with automatic RBF retries.

    Guarantees a transaction will never hang pending for 30+ minutes:
    1. Always queries live EIP-1559 fees right before signing (no hardcoded Gwei).
    2. If Galileo rejects with `minimum required priority fee <wei>`, raises the
       priority fee immediately above that floor and retries.
    3. If a broadcast transaction is not mined within `wait_timeout` seconds,
       re-signs and replaces it using the EXACT SAME nonce and a +`bump_percent`%
       fee bump (Replace-By-Fee).
    """
    sender = account.address
    # Use "latest" nonce so any evicted/ungossiped ghost tx on a different RPC does
    # not create a permanent nonce gap.
    nonce = tx.get("nonce")
    if nonce is None:
        nonce = w3.eth.get_transaction_count(sender, "latest")

    chain_id = tx.get("chainId") or w3.eth.chain_id

    base_tx = dict(tx)
    base_tx.pop("gasPrice", None)
    base_tx["from"] = sender
    base_tx["nonce"] = nonce
    base_tx["chainId"] = chain_id

    if "gas" not in base_tx:
        est = w3.eth.estimate_gas({k: v for k, v in base_tx.items() if k in ("from", "to", "data", "value")})
        base_tx["gas"] = max(21_000, int(est * (100 + gas_buffer_pct) / 100))

    priority, max_fee = get_live_eip1559_fees(w3)
    last_tx_hash: str | None = None

    for attempt in range(1, max_attempts + 1):
        attempt_tx = dict(base_tx)
        attempt_tx["maxPriorityFeePerGas"] = priority
        attempt_tx["maxFeePerGas"] = max_fee

        signed = account.sign_transaction(attempt_tx)
        try:
            raw_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
            last_tx_hash = raw_hash.hex()
            if not last_tx_hash.startswith("0x"):
                last_tx_hash = "0x" + last_tx_hash
        except Exception as exc:
            msg = str(exc)
            m = _MIN_PRIO_RE.search(msg)
            if m and attempt < max_attempts:
                min_wei = int(m.group(1))
                priority = max(int(min_wei * 1.15), int(priority * (100 + bump_percent) / 100))
                max_fee = max(max_fee, priority + max(1_000_000_000, priority // 10))
                continue
            if "already known" not in msg.lower():
                raise

        try:
            receipt = w3.eth.wait_for_transaction_receipt(last_tx_hash, timeout=wait_timeout)
            return dict(receipt)
        except TimeExhausted:
            if attempt == max_attempts:
                raise TimeoutError(
                    f"Transaction {last_tx_hash} (nonce={nonce}) was not mined after "
                    f"{max_attempts} attempts (final maxPriorityFee={priority / 1e9:.2f} Gwei)."
                )
            # Re-fetch live oracle fees and bump by at least bump_percent for RBF.
            live_prio, live_max = get_live_eip1559_fees(w3)
            priority = max(live_prio, int(priority * (100 + bump_percent) / 100))
            max_fee = max(live_max, int(max_fee * (100 + bump_percent) / 100), priority + 1_000_000_000)
            time.sleep(1)

    raise RuntimeError(f"Failed to submit transaction after {max_attempts} attempts")
