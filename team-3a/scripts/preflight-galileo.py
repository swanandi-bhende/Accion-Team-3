"""Pre-demo readiness check for 0G Galileo Testnet (Teams 3a, 3b, 3c).

Run before any live Galileo integration run or demo:
    python scripts/preflight-galileo.py

Checks:
1. Canonical Galileo RPC connectivity (`https://evmrpc-testnet.0g.ai`, chain ID 16602)
2. Live EIP-1559 gas fees & per-call / full-lifecycle cost estimates
3. Recent network liveness via Chainscan (last mined tx & gas prices)
4. Deployed contract wiring + Team 3b prover authorization on TaskManager
5. Every demo wallet's 0G balance (vs live gas cost), TEST balance, and pending nonce
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / ".env")

from scripts.galileo_tx import GALILEO_CHAIN_ID, GALILEO_RPC_URL, get_live_eip1559_fees  # noqa: E402

# (label, address, min_calls_at_live_gas, min_test_tokens)
DEMO_WALLETS = [
    ("3A_DEPLOYER", "0x20ce810d4bE4E5a883996Fd1B7DC967cA66765eb", 2, 0),
    ("3B_PROVER", "0x28FB61Dc27a37091f53C0c37b5026AdBbF5E1F46", 5, 0),
    ("3B_CREATOR", "0xbfBf7Ca4f33993fA8b918d38286dad927231FB72", 4, 10),
    ("3B_BIDDER", "0x97Fd7Be440757617B426FF68A85f58Ea34a7bfe6", 2, 0),
    ("3C_CREATOR", "0x5DF20Bf370B08316613A93242aF6e871e4B7e8Ef", 5, 20),
    ("3C_TEXT_ANALYST", "0x1Ecf4FAAF7cA8e5dd4Cd42056d13C1B60e73b813", 2, 0),
    ("3C_SUMMARIZER", "0xb5DBfceb4B19423C5ecE43883b509303D5469434", 2, 0),
    ("3C_DATA_ANALYST", "0x243868Df229C7b4DBD46DF0a4E4f0476913c1858", 2, 0),
]

AVG_CONTRACT_CALL_GAS = 150_000


def _call_view(w3: Web3, addr: str, fn_name: str, args=None, in_types=None, out_type="address"):
    inputs = [{"name": f"a{i}", "type": t} for i, t in enumerate(in_types or [])]
    abi = [{"name": fn_name, "type": "function", "stateMutability": "view", "inputs": inputs, "outputs": [{"name": "", "type": out_type}]}]
    c = w3.eth.contract(address=Web3.to_checksum_address(addr), abi=abi)
    return c.functions[fn_name](*(args or [])).call()


def main() -> int:
    rpc_url = os.getenv("OG_RPC_URL") or GALILEO_RPC_URL
    manifest_path = REPO_ROOT / "deployments" / "galileo.json"
    d = json.loads(manifest_path.read_text())

    print("=" * 78)
    print("  0G GALILEO TESTNET — CROSS-TEAM INTEGRATION PREFLIGHT")
    print("=" * 78)
    print(f"RPC URL : {rpc_url}")

    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 15}))
    if not w3.is_connected():
        print("[FAIL] Cannot reach Galileo RPC.")
        return 1

    chain_id = w3.eth.chain_id
    latest = w3.eth.get_block("latest")
    print(f"Chain ID: {chain_id} (expected {GALILEO_CHAIN_ID}) | Head block: {latest['number']}")
    if chain_id != GALILEO_CHAIN_ID:
        print("[FAIL] Wrong chain ID.")
        return 1

    # 1. Live gas check
    prio_wei, max_fee_wei = get_live_eip1559_fees(w3)
    base_fee = int(latest.get("baseFeePerGas") or 0)
    call_cost_0g = (AVG_CONTRACT_CALL_GAS * max_fee_wei) / 1e18
    lifecycle_cost_0g = (500_000 * max_fee_wei) / 1e18
    print("\n[1] LIVE GAS ORACLE (dynamic EIP-1559, +10% buffer)")
    print(f"    baseFeePerGas        : {base_fee} wei")
    print(f"    maxPriorityFeePerGas : {prio_wei / 1e9:.2f} Gwei")
    print(f"    maxFeePerGas         : {max_fee_wei / 1e9:.2f} Gwei")
    print(f"    Est. 150k-gas call   : {call_cost_0g:.4f} 0G")
    print(f"    Est. full 5-tx task  : {lifecycle_cost_0g:.4f} 0G")

    # 2. Recent Chainscan liveness
    print("\n[2] NETWORK LIVENESS (Chainscan latest mined transactions)")
    try:
        req = urllib.request.Request(
            "https://chainscan-galileo.0g.ai/v1/transaction?limit=10&reverse=true",
            headers={"User-Agent": "team3a-preflight"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            items = json.loads(resp.read().decode()).get("result", {}).get("list", [])
        if items:
            newest = items[0]
            age_min = max(0.0, (time.time() - int(newest["timestamp"])) / 60.0)
            gweis = sorted({round(int(it["gasPrice"]) / 1e9, 1) for it in items})
            print(f"    Last mined tx : block {newest['epochNumber']} ({age_min:.1f} min ago)")
            print(f"    Mined gas Gwei: {gweis}")
        else:
            print("    [WARN] Chainscan returned no recent transactions.")
    except Exception as exc:
        print(f"    [WARN] Chainscan check skipped: {exc}")

    # 3. Contract wiring & Prover authorization
    print("\n[3] CONTRACT WIRING & PROVER ALLOW-LIST")
    issues: list[str] = []
    checks = [
        ("EscrowContract.token", d["EscrowContract"], "token", d["Token"]),
        ("EscrowContract.settlementContract", d["EscrowContract"], "settlementContract", d["SettlementContract"]),
        ("EscrowContract.taskManager", d["EscrowContract"], "taskManager", d["TaskManager"]),
        ("TaskManager.settlementContract", d["TaskManager"], "settlementContract", d["SettlementContract"]),
        ("SettlementContract.escrow", d["SettlementContract"], "escrow", d["EscrowContract"]),
        ("SettlementContract.taskManager", d["SettlementContract"], "taskManager", d["TaskManager"]),
        ("StakingContract.settlementContract", d["StakingContract"], "settlementContract", d["SettlementContract"]),
    ]
    for label, target, fn, expected in checks:
        actual = _call_view(w3, target, fn)
        ok = actual.lower() == expected.lower()
        print(f"    [{'OK' if ok else 'FAIL'}] {label} == {actual}")
        if not ok:
            issues.append(f"Wiring mismatch on {label}")

    prover_ok = _call_view(
        w3, d["TaskManager"], "isProver", [Web3.to_checksum_address(d["Prover"])], ["address"], "bool"
    )
    print(f"    [{'OK' if prover_ok else 'FAIL'}] TaskManager.isProver({d['Prover']}) == {prover_ok}")
    if not prover_ok:
        issues.append("Team 3B prover is NOT authorized on TaskManager")

    # 4. Wallet balances & stuck-nonce check
    print("\n[4] TEAM WALLET HEALTH (balances vs live gas + nonce check)")
    print(f"    {'Wallet':16s} {'0G Balance':>12s} {'Needed (>=)':>12s} {'TEST':>10s} {'Nonces':>10s}  Status")
    print("    " + "-" * 72)
    topups: list[tuple[str, str, float]] = []
    for label, raw_addr, min_calls, min_test in DEMO_WALLETS:
        addr = Web3.to_checksum_address(raw_addr)
        og_bal = float(w3.from_wei(w3.eth.get_balance(addr), "ether"))
        test_bal = _call_view(w3, d["Token"], "balanceOf", [addr], ["address"], "uint256") / 1e18
        n_latest = w3.eth.get_transaction_count(addr, "latest")
        n_pending = w3.eth.get_transaction_count(addr, "pending")
        needed_0g = round(min_calls * call_cost_0g, 3)

        flags = []
        if og_bal < needed_0g:
            flags.append("LOW 0G")
            topups.append((label, addr, round(max(needed_0g * 2 - og_bal, 0.2), 2)))
        if test_bal < min_test:
            flags.append("LOW TEST")
        if n_pending > n_latest:
            flags.append("STUCK NONCE")

        status = "OK" if not flags else ", ".join(flags)
        if flags:
            issues.append(f"{label}: {status} (has {og_bal:.4f} 0G, needs >= {needed_0g:.3f} 0G)")
        print(f"    {label:16s} {og_bal:12.4f} {needed_0g:12.3f} {test_bal:10.1f} {f'{n_latest}/{n_pending}':>10s}  [{status}]")

    print("\n" + "=" * 78)
    if not issues:
        print("  PREFLIGHT PASSED — All contracts and wallets are ready for Galileo demo!")
        print("=" * 78)
        return 0

    print(f"  PREFLIGHT FOUND {len(issues)} ITEM(S) NEEDING ATTENTION:")
    for item in issues:
        print(f"   - {item}")
    if topups:
        print("\n  Suggested 0G top-ups (for 2x demo headroom at live gas):")
        for label, addr, amt in topups:
            print(f"   - {label:16s} ({addr}): +{amt:.2f} 0G")
    print("=" * 78)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
