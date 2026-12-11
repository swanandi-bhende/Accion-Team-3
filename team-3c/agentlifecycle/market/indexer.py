"""ChainMarketIndexer: Team 3A's market events, cached in SQLite.

Implements interfaces.market_index.MarketIndexReader (Stream A, manual A1).

Every few seconds ``sync_once`` reads the new TaskManager / EscrowContract /
SettlementContract events (one eth_getLogs request per block chunk, only up
to ``safe_head`` = latest block minus confirmations) and applies them in
block/log order inside one SQLite transaction. Each event is applied once
(keyed by "txhash:logindex"), and the last processed block is saved, so a
restart continues where it stopped without double counting.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from chain.client import ChainEvent, TeamAChainClient
from chain.errors import ChainError
from interfaces.market_index import IndexedAward, IndexedBid, IndexedTask

logger = logging.getLogger("team3c.market.indexer")

_TASK_COLUMNS = (
    "task_id", "creator", "description_hash", "deadline", "bounty_units",
    "status", "created_block", "funded_units", "worker", "bid_count",
    "artifact_hash", "settlement_json",
)


class ChainMarketIndexer:
    def __init__(
        self,
        client: TeamAChainClient,
        database: str | Path = "data/team3c-market-index.sqlite3",
    ) -> None:
        self.client = client
        self.database = str(database)
        self._memory = self.database == ":memory:"
        self._uri = (
            f"file:t3c-index-{uuid.uuid4().hex}?mode=memory&cache=shared"
            if self._memory else self.database
        )
        self._keeper: sqlite3.Connection | None = None
        if self._memory:
            self._keeper = sqlite3.connect(self._uri, uri=True, check_same_thread=False)
        else:
            Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS cursor (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    last_block INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS seen_events (event_key TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY, creator TEXT NOT NULL,
                    description_hash TEXT NOT NULL, deadline INTEGER NOT NULL,
                    bounty_units TEXT NOT NULL, status TEXT NOT NULL,
                    created_block INTEGER NOT NULL, funded_units TEXT NOT NULL DEFAULT '0',
                    worker TEXT, bid_count INTEGER NOT NULL DEFAULT 0,
                    artifact_hash TEXT, settlement_json TEXT);
                CREATE TABLE IF NOT EXISTS bids (
                    task_id TEXT NOT NULL, bidder TEXT NOT NULL,
                    price_units TEXT NOT NULL, eta_seconds INTEGER NOT NULL,
                    block_number INTEGER NOT NULL, tx_hash TEXT NOT NULL,
                    PRIMARY KEY (task_id, bidder));
                CREATE TABLE IF NOT EXISTS awards (
                    event_key TEXT PRIMARY KEY, task_id TEXT NOT NULL,
                    worker TEXT NOT NULL, block_number INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, created_block);
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection, commit on success (roll back on error), ALWAYS close.

        ``with sqlite3.connect(...) as db`` alone commits but never closes the
        file. On Windows an open SQLite file cannot be deleted or moved, so
        every use goes through this helper.
        """
        connection = self._open_connection()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _open_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._uri, uri=self._memory, timeout=30, check_same_thread=False
        )
        connection.row_factory = sqlite3.Row
        if not self._memory:
            connection.execute("PRAGMA journal_mode=WAL")
        return connection

    # ---------------------------------------------------------------- syncing
    @property
    def last_block(self) -> int | None:
        with self._connect() as db:
            row = db.execute("SELECT last_block FROM cursor WHERE id=1").fetchone()
        return None if row is None else int(row["last_block"])

    async def sync_once(self) -> int:
        """Apply new events up to the safe head. Returns how many were applied."""
        async with self._lock:
            return await asyncio.to_thread(self._sync_once)

    def _sync_once(self) -> int:
        head = self.client.safe_head()
        last = self.last_block
        if last is None:
            configured = self.client.settings.index_start_block
            if configured == "latest":
                # Only events AFTER this first run: remember the current head.
                self._save_cursor_only(head)
                return 0
            if configured is None:
                start = self.client.settings.start_block
            else:
                start = int(configured)
        else:
            start = last + 1
        if start > head:
            if last is None:
                self._save_cursor_only(start - 1)
            return 0

        events = self.client.get_market_events(start, head)
        missing = self._tasks_missing_creation(events)
        snapshots = {task_id: self.client.get_task(task_id) for task_id in missing}
        escrow = {
            task_id: self.client.escrow_balance(task_id)
            for task_id, task in snapshots.items() if task is not None
        }

        applied = 0
        with self._connect() as db:
            db.execute("BEGIN")
            try:
                for task_id, chain_task in snapshots.items():
                    if chain_task is not None:
                        self._insert_snapshot(db, chain_task, escrow[task_id])
                for event in events:
                    if db.execute(
                        "SELECT 1 FROM seen_events WHERE event_key=?", (event.key,)
                    ).fetchone():
                        continue
                    # A snapshot already holds the escrow balance; adding this
                    # batch's deposits again would double count them.
                    if not (event.name == "TaskFunded"
                            and event.args.get("taskId") in snapshots):
                        self._apply(db, event)
                    db.execute("INSERT INTO seen_events VALUES (?)", (event.key,))
                    applied += 1
                db.execute(
                    "INSERT INTO cursor (id, last_block) VALUES (1, ?) "
                    "ON CONFLICT(id) DO UPDATE SET last_block=excluded.last_block",
                    (head,),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        return applied

    def _save_cursor_only(self, block: int) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO cursor (id, last_block) VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET last_block=excluded.last_block",
                (max(block, 0),),
            )

    def _tasks_missing_creation(self, events: list[ChainEvent]) -> set[str]:
        """Tasks that have events in this batch but were created before the
        indexer's start block (we never saw their TaskCreated)."""
        created_here = {e.args["taskId"] for e in events if e.name == "TaskCreated"}
        mentioned = {e.args["taskId"] for e in events if "taskId" in e.args}
        candidates = mentioned - created_here
        if not candidates:
            return set()
        with self._connect() as db:
            known = {
                row["task_id"] for row in db.execute(
                    f"SELECT task_id FROM tasks WHERE task_id IN "
                    f"({','.join('?' * len(candidates))})",
                    tuple(candidates),
                )
            }
        return candidates - known

    @staticmethod
    def _insert_snapshot(db: sqlite3.Connection, task: Any, escrow_units: int) -> None:
        """Insert a task first seen through a later event (it was created
        before the indexer's start block), using the chain's CURRENT status
        and escrow balance. Later events in the batch add bids/awards; status
        updates never move a task backwards."""
        db.execute(
            "INSERT OR IGNORE INTO tasks (task_id, creator, description_hash, deadline, "
            "bounty_units, status, created_block, funded_units) VALUES (?,?,?,?,?,?,?,?)",
            (task.task_id, task.creator, task.description_hash, task.deadline,
             str(task.bounty_units), task.status, 0, str(int(escrow_units))),
        )

    def _apply(self, db: sqlite3.Connection, event: ChainEvent) -> None:
        args = event.args
        task_id = args.get("taskId")
        name = event.name
        if name == "TaskCreated":
            db.execute(
                "INSERT OR IGNORE INTO tasks (task_id, creator, description_hash, "
                "deadline, bounty_units, status, created_block) VALUES (?,?,?,?,?,?,?)",
                (task_id, args["creator"], args["descriptionHash"], int(args["deadline"]),
                 str(int(args["bountyAmount"])), "Open", event.block_number),
            )
        elif name == "TaskFunded":
            row = db.execute(
                "SELECT funded_units FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if row is not None:
                total = int(row["funded_units"]) + int(args["amount"])
                db.execute(
                    "UPDATE tasks SET funded_units=? WHERE task_id=?", (str(total), task_id)
                )
        elif name == "BidPlaced":
            inserted = db.execute(
                "INSERT OR IGNORE INTO bids VALUES (?,?,?,?,?,?)",
                (task_id, args["bidder"], str(int(args["price"])), int(args["etaSeconds"]),
                 event.block_number, event.tx_hash),
            ).rowcount
            if inserted:
                db.execute(
                    "UPDATE tasks SET bid_count = bid_count + 1 WHERE task_id=?", (task_id,)
                )
        elif name == "BidAccepted":
            db.execute(
                "INSERT OR IGNORE INTO awards VALUES (?,?,?,?)",
                (event.key, task_id, args["worker"], event.block_number),
            )
            db.execute(
                "UPDATE tasks SET worker=?, status=CASE WHEN status='Open' "
                "THEN 'InProgress' ELSE status END WHERE task_id=?",
                (args["worker"], task_id),
            )
        elif name == "ArtifactRecorded":
            db.execute(
                "UPDATE tasks SET artifact_hash=? WHERE task_id=?",
                (args["contentHash"], task_id),
            )
        elif name == "TaskCompleted":
            db.execute(
                "UPDATE tasks SET status=CASE WHEN status IN ('Open','InProgress') "
                "THEN 'Completed' ELSE status END WHERE task_id=?",
                (task_id,),
            )
        elif name == "TaskSettled":
            settlement = {
                "worker": args["worker"],
                "workerAmount": str(int(args["workerAmount"])),
                "stakerAmount": str(int(args["stakerAmount"])),
                "treasuryAmount": str(int(args["treasuryAmount"])),
                "tx_hash": event.tx_hash,
                "block_number": event.block_number,
            }
            db.execute(
                "UPDATE tasks SET status='Settled', settlement_json=? WHERE task_id=?",
                (json.dumps(settlement), task_id),
            )
        # ProofSubmitted (Team 3B) is ignored today; TaskCompleted covers status.

    async def run_forever(
        self,
        interval_seconds: float = 5.0,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        stop_event = stop_event or asyncio.Event()
        while not stop_event.is_set():
            try:
                await self.sync_once()
            except ChainError as exc:
                logger.warning("indexer sync failed (will retry): %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                pass

    # ------------------------------------------------------- MarketIndexReader
    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> IndexedTask:
        return IndexedTask(
            task_id=row["task_id"],
            creator=row["creator"],
            description_hash=row["description_hash"],
            deadline=int(row["deadline"]),
            bounty_units=int(row["bounty_units"]),
            status=row["status"],
            created_block=int(row["created_block"]),
            funded_units=int(row["funded_units"]),
            worker=row["worker"],
            bid_count=int(row["bid_count"]),
            artifact_hash=row["artifact_hash"],
            settlement=json.loads(row["settlement_json"]) if row["settlement_json"] else None,
        )

    async def list_tasks(
        self, *, status: str | None = None, limit: int = 100, offset: int = 0
    ) -> list[IndexedTask]:
        def query() -> list[IndexedTask]:
            sql = f"SELECT {', '.join(_TASK_COLUMNS)} FROM tasks"
            params: list[Any] = []
            if status is not None:
                sql += " WHERE status=?"
                params.append(status)
            sql += " ORDER BY created_block DESC, rowid DESC LIMIT ? OFFSET ?"
            params += [int(limit), int(offset)]
            with self._connect() as db:
                return [self._row_to_task(r) for r in db.execute(sql, params)]
        return await asyncio.to_thread(query)

    async def get_task(self, task_id: str) -> IndexedTask | None:
        def query() -> IndexedTask | None:
            with self._connect() as db:
                row = db.execute(
                    f"SELECT {', '.join(_TASK_COLUMNS)} FROM tasks WHERE task_id=?",
                    (str(task_id).lower(),),
                ).fetchone()
            return None if row is None else self._row_to_task(row)
        return await asyncio.to_thread(query)

    async def list_bids(self, task_id: str) -> list[IndexedBid]:
        def query() -> list[IndexedBid]:
            with self._connect() as db:
                rows = db.execute(
                    "SELECT * FROM bids WHERE task_id=? ORDER BY block_number, rowid",
                    (str(task_id).lower(),),
                ).fetchall()
            return [
                IndexedBid(
                    task_id=r["task_id"], bidder=r["bidder"],
                    price_units=int(r["price_units"]), eta_seconds=int(r["eta_seconds"]),
                    block_number=int(r["block_number"]), tx_hash=r["tx_hash"],
                )
                for r in rows
            ]
        return await asyncio.to_thread(query)

    async def awards_for(self, workers: list[str]) -> list[IndexedAward]:
        wanted = {w.lower() for w in workers}
        def query() -> list[IndexedAward]:
            with self._connect() as db:
                rows = db.execute(
                    "SELECT * FROM awards ORDER BY block_number, rowid"
                ).fetchall()
            return [
                IndexedAward(
                    task_id=r["task_id"], worker=r["worker"],
                    block_number=int(r["block_number"]), event_key=r["event_key"],
                )
                for r in rows if r["worker"].lower() in wanted
            ]
        return await asyncio.to_thread(query)
