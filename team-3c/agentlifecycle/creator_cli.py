"""Creator command-line tool: create, fund, accept and complete Team 3A tasks.

Same actions as the UI's MetaMask buttons, for testing and as a fallback.
Uses CREATOR_WALLET_KEY from agentlifecycle/.env. Run from agentlifecycle:

  python creator_cli.py create --title "Word count" --description "Count the words and characters in the attached text and report the totals." --input-file sample.txt --input-type text --bounty 10 --deadline-minutes 120
  python creator_cli.py fund TASK_ID --amount 10        (approve + deposit)
  python creator_cli.py bids TASK_ID
  python creator_cli.py accept TASK_ID BIDDER_ADDRESS
  python creator_cli.py complete TASK_ID               (after reviewing the result)
  python creator_cli.py show TASK_ID

`create` stores the task details in the same SQLite file as the service
(TEAM3C_MARKET_DATABASE), or posts them to the API with --api URL. Do not use
this tool and MetaMask with the creator wallet at the same moment (nonce).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from decimal import Decimal
from pathlib import Path

from chain.client import TeamAChainClient
from chain.errors import ChainError
from chain.settings import load_chain_settings, load_local_env
from market.metadata import SQLiteTaskDetailsStore, TaskDetails, TaskInput
from wallet.local_wallet import CREATOR_KEY_ENV, WalletConfigurationError, wallet_from_env

EXPLORER = "https://chainscan-galileo.0g.ai"


def _tx(label: str, tx_hash: str) -> None:
    print(f"  {label}: {tx_hash}")
    print(f"     {EXPLORER}/tx/{tx_hash}")


def _store_details(details: TaskDetails, api: str | None) -> str:
    if api:
        import httpx

        response = httpx.post(
            f"{api.rstrip('/')}/api/task-details",
            json=details.model_dump(mode="json", exclude_none=True), timeout=30,
        )
        response.raise_for_status()
        return response.json()["description_hash"]
    store = SQLiteTaskDetailsStore(
        os.getenv("TEAM3C_MARKET_DATABASE", "").strip() or "data/team3c-market.sqlite3"
    )
    return asyncio.run(store.put_details(details))


def cmd_create(client, creator, args) -> None:
    content = Path(args.input_file).read_text(encoding="utf-8") if args.input_file else None
    details = TaskDetails(
        title=args.title,
        description=args.description,
        input=TaskInput(type=args.input_type, content=content) if content else None,
        created_by=creator.address,
        salt=str(time.time_ns()),
    )
    digest = _store_details(details, args.api)
    print(f"Task details stored. descriptionHash = {digest}")
    bounty = client.to_units(Decimal(args.bounty))
    deadline = int(time.time()) + args.deadline_minutes * 60
    result, task_id = client.create_task(creator, digest, deadline, bounty)
    print(f"Task created: {task_id}")
    _tx("createTask", result.tx_hash)
    if not args.no_fund:
        _fund(client, creator, task_id, bounty)


def _fund(client, creator, task_id: str, amount_units: int) -> None:
    balance = client.token_balance(creator.address)
    if balance < amount_units:
        raise SystemExit(
            f"Not enough {client.settings.token_symbol}: have {client.from_units(balance)}, "
            f"need {client.from_units(amount_units)}"
        )
    _tx("approve", client.approve_escrow(creator, amount_units).tx_hash)
    _tx("deposit", client.deposit(creator, task_id, amount_units).tx_hash)
    print(f"Escrow now holds {client.from_units(client.escrow_balance(task_id))} "
          f"{client.settings.token_symbol}")


def cmd_fund(client, creator, args) -> None:
    _fund(client, creator, args.task_id, client.to_units(Decimal(args.amount)))


def cmd_bids(client, _creator, args) -> None:
    head = client.block_number()
    start = max(client.settings.start_block, head - args.blocks)
    events = client.get_events("BidPlaced", start, head, {"taskId": args.task_id})
    if not events:
        print(f"No bids in the last {args.blocks} blocks.")
    for event in events:
        print(f"  bidder {event.args['bidder']}  price "
              f"{client.from_units(event.args['price'])} {client.settings.token_symbol}  "
              f"eta {event.args['etaSeconds']}s  tx {event.tx_hash}")


def cmd_accept(client, creator, args) -> None:
    _tx("acceptBid", client.accept_bid(creator, args.task_id, args.bidder).tx_hash)


def cmd_complete(client, creator, args) -> None:
    _tx("markComplete", client.mark_complete(creator, args.task_id).tx_hash)
    print("The winning agent's service will now call settleTask automatically.")


def cmd_show(client, _creator, args) -> None:
    task = client.get_task(args.task_id)
    if task is None:
        raise SystemExit("Task not found on chain.")
    print(json.dumps({
        "task_id": task.task_id,
        "status": task.status,
        "creator": task.creator,
        "description_hash": task.description_hash,
        "bounty": str(client.from_units(task.bounty_units)),
        "escrow": str(client.from_units(client.escrow_balance(task.task_id))),
        "worker": client.task_worker(task.task_id),
        "artifact_hash": client.artifact_hash(task.task_id),
        "deadline": task.deadline,
    }, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create")
    p.add_argument("--title", required=True)
    p.add_argument("--description", required=True)
    p.add_argument("--input-file")
    p.add_argument("--input-type", choices=["text", "csv"], default="text")
    p.add_argument("--bounty", required=True, help="in TEST, e.g. 10")
    p.add_argument("--deadline-minutes", type=int, default=120)
    p.add_argument("--api", help="post details to this API instead of the local file")
    p.add_argument("--no-fund", action="store_true", help="create only, fund later")
    p = sub.add_parser("fund")
    p.add_argument("task_id")
    p.add_argument("--amount", required=True)
    p = sub.add_parser("bids")
    p.add_argument("task_id")
    p.add_argument("--blocks", type=int, default=20000, help="how far back to look")
    p = sub.add_parser("accept")
    p.add_argument("task_id")
    p.add_argument("bidder")
    for name in ("complete", "show"):
        sub.add_parser(name).add_argument("task_id")
    args = parser.parse_args(argv)

    load_local_env()
    client = TeamAChainClient.from_settings(load_chain_settings())
    try:
        creator = wallet_from_env(CREATOR_KEY_ENV, label="creator")
    except WalletConfigurationError as exc:
        print(f"SETUP FAILED: {exc}")
        return 1
    print(f"Creator wallet: {creator.address}")
    handlers = {"create": cmd_create, "fund": cmd_fund, "bids": cmd_bids,
                "accept": cmd_accept, "complete": cmd_complete, "show": cmd_show}
    try:
        handlers[args.command](client, creator, args)
    except ChainError as exc:
        print(f"FAILED: {type(exc).__name__}: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
