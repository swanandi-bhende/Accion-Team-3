"""Check Team 3C's connection to Team 3A's contracts on 0G Galileo.

READ-ONLY by default (costs nothing). Run from the agentlifecycle folder:

    .venv\\Scripts\\python check_galileo.py
    .venv\\Scripts\\python check_galileo.py --send-test-tx   # 1 tiny tx (gas only)

It checks, in order:
  1. The RPC answers and its chain ID equals the one in chain/abi/galileo.json.
  2. Team 3A's contracts exist at the pinned addresses (code is deployed).
  3. The TEST token's symbol/decimals match the deployment file.
  4. The largest block range the RPC accepts for eth_getLogs
     (set CHAIN_LOG_CHUNK_BLOCKS to the value it prints).
  5. Every wallet key in the environment (.env): address, 0G gas, TEST.
  6. With --send-test-tx: the creator wallet signs and sends approve(escrow, 0)
     - proves signing + sending works. Costs a little 0G gas, moves no tokens.

Keys are read from environment variables / agentlifecycle/.env only and are
never printed. Exit code 0 = all required checks passed.
"""

from __future__ import annotations

import os
import sys

from chain.client import TeamAChainClient
from chain.errors import ChainError
from chain.settings import load_chain_settings, load_local_env
from wallet.local_wallet import CREATOR_KEY_ENV, LocalWallet, WalletConfigurationError


def _wallets_from_env() -> list[tuple[str, LocalWallet]]:
    found = []
    names = [CREATOR_KEY_ENV] + sorted(
        n for n in os.environ if n.startswith("AGENT_WALLET_KEY_")
    )
    for name in names:
        value = os.getenv(name, "").strip()
        if not value:
            continue
        try:
            found.append((name, LocalWallet(value, label=name)))
        except WalletConfigurationError as exc:
            print(f"  FAIL {name}: {exc}")
    return found


def _largest_log_range(client: TeamAChainClient, head: int) -> int | None:
    for size in (5000, 2000, 1000, 500, 100):
        try:
            client.contracts["TaskManager"].events.TaskCreated.get_logs(
                from_block=max(0, head - size + 1), to_block=head
            )
            return size
        except Exception:
            continue
    return None


def main() -> int:
    load_local_env()
    settings = load_chain_settings()
    client = TeamAChainClient.from_settings(settings)
    failures = 0
    print(f"RPC: {settings.rpc_url}")

    # 1. RPC + chain ID
    try:
        chain_id = int(client.w3.eth.chain_id)
        head = client.block_number()
    except Exception as exc:
        print(f"FAIL RPC unreachable: {type(exc).__name__}: {exc}")
        return 1
    ok = chain_id == settings.chain_id
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'} chain ID {chain_id} (expected {settings.chain_id}); "
          f"latest block {head}")

    # 2. Contracts deployed
    for name in ("TaskManager", "EscrowContract", "SettlementContract", "Token"):
        address = settings.address(name)
        has_code = len(client.w3.eth.get_code(address)) > 0
        failures += not has_code
        print(f"{'PASS' if has_code else 'FAIL'} {name} code at {address}")

    # 3. Token metadata
    try:
        token = client.contracts["Token"].functions
        symbol, decimals = token.symbol().call(), int(token.decimals().call())
        ok = decimals == settings.token_decimals
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'} token {symbol}, {decimals} decimals "
              f"(deployment file says {settings.token_decimals})")
        task_count = client.contracts["TaskManager"].functions.taskCount().call()
        print(f"INFO TaskManager.taskCount = {task_count}")
    except Exception as exc:
        failures += 1
        print(f"FAIL token/TaskManager read: {type(exc).__name__}: {exc}")

    # 4. Log range
    size = _largest_log_range(client, head)
    if size is None:
        failures += 1
        print("FAIL eth_getLogs refused even 100 blocks; ask Team 3A for an RPC")
    else:
        note = "" if size >= settings.log_chunk_blocks else (
            f"  -> set CHAIN_LOG_CHUNK_BLOCKS={size} (now {settings.log_chunk_blocks})"
        )
        print(f"PASS eth_getLogs accepts {size}-block ranges{note}")
    print(f"INFO blocks since Team 3A deployment: {head - settings.start_block}")

    # 5. Wallets
    wallets = _wallets_from_env()
    if not wallets:
        print("WARN no wallet keys found (CREATOR_WALLET_KEY / AGENT_WALLET_KEY_*)")
    for name, wallet in wallets:
        gas = client.native_balance(wallet.address)
        test = client.token_balance(wallet.address)
        status = "PASS" if gas > 0 else "WARN"
        print(f"{status} {name}: {wallet.address}  0G={client.w3.from_wei(gas, 'ether')}  "
              f"{settings.token_symbol}={client.from_units(test)}"
              + ("" if gas > 0 else "  (no gas yet: ask Team 3A to fund it)"))

    # 6. Optional signed transaction
    if "--send-test-tx" in sys.argv[1:]:
        creator = next((w for n, w in wallets if n == CREATOR_KEY_ENV), None)
        if creator is None:
            failures += 1
            print("FAIL --send-test-tx needs CREATOR_WALLET_KEY")
        else:
            try:
                result = client.approve_escrow(creator, 0)
                print(f"PASS signed transaction mined: {result.tx_hash} "
                      f"(block {result.block_number})")
            except ChainError as exc:
                failures += 1
                print(f"FAIL test transaction: {type(exc).__name__}: {exc}")

    print("\nALL REQUIRED CHECKS PASSED" if not failures else f"\n{failures} CHECK(S) FAILED")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
