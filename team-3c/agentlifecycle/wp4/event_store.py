"""Durable append-only event history and recoverable execution ledger for WP1-WP4."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Iterator


class SQLiteEventStore:
    def __init__(self, database: str | Path = "data/wp4-events.sqlite3") -> None:
        self.database = str(database)
        self._memory_uri = self.database == ":memory:"
        self._uri = (
            f"file:wp4-{uuid.uuid4().hex}?mode=memory&cache=shared"
            if self._memory_uri else self.database
        )
        self._keeper: sqlite3.Connection | None = None

        if self._memory_uri:
            self._keeper = sqlite3.connect(
                self._uri, uri=True, timeout=30, check_same_thread=False
            )
        else:
            Path(self.database).parent.mkdir(parents=True, exist_ok=True)

        self._initialize()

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
            self._uri,
            uri=self._memory_uri,
            timeout=30,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")

        if not self._memory_uri:
            connection.execute("PRAGMA journal_mode=WAL")

        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            existing = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='events'"
            ).fetchone()

            if existing is None:
                self._create_events_table(db)
            else:
                columns = {
                    row["name"]
                    for row in db.execute("PRAGMA table_info(events)").fetchall()
                }

                # Migrate the original WP4 schema without losing event history.
                if "event_seq" not in columns:
                    db.execute("ALTER TABLE events RENAME TO events_legacy")
                    self._create_events_table(db)

                    legacy_rows = db.execute(
                        """SELECT event_id,event_type,agent_id,task_id,
                                  occurred_at,environment,payload_json
                           FROM events_legacy
                           ORDER BY occurred_at,event_id"""
                    ).fetchall()

                    for row in legacy_rows:
                        db.execute(
                            """INSERT OR IGNORE INTO events
                               (event_id,event_type,agent_id,task_id,
                                occurred_at,environment,payload_json)
                               VALUES (?,?,?,?,?,?,?)""",
                            tuple(row),
                        )

                    db.execute("DROP TABLE events_legacy")

            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_task_time "
                "ON events(task_id,event_seq)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_agent_time "
                "ON events(agent_id,event_seq)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_type_time "
                "ON events(event_type,event_seq)"
            )

            db.execute(
                """CREATE TABLE IF NOT EXISTS execution_ledger (
                    task_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    job_id TEXT,
                    agent_id TEXT,
                    updated_at TEXT NOT NULL,
                    detail_json TEXT NOT NULL
                )"""
            )

    @staticmethod
    def _create_events_table(db: sqlite3.Connection) -> None:
        db.execute(
            """CREATE TABLE IF NOT EXISTS events (
                event_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                agent_id TEXT,
                task_id TEXT,
                occurred_at TEXT NOT NULL,
                environment TEXT NOT NULL DEFAULT 'unknown',
                payload_json TEXT NOT NULL
            )"""
        )

    async def write_event(self, event: Mapping[str, object]) -> str:
        return await asyncio.to_thread(self._write_event, dict(event))

    def _write_event(self, event: dict[str, object]) -> str:
        event_id = str(event.get("event_id") or uuid.uuid4())
        occurred_at = str(
            event.get("occurred_at") or datetime.now(timezone.utc).isoformat()
        )
        payload = json.dumps(
            event, sort_keys=True, separators=(",", ":"), default=str
        )

        with self._connect() as db:
            db.execute(
                """INSERT OR IGNORE INTO events
                   (event_id,event_type,agent_id,task_id,occurred_at,
                    environment,payload_json)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    event_id,
                    str(event.get("event_type") or "unknown"),
                    _optional_str(event.get("agent_id")),
                    _optional_str(event.get("task_id")),
                    occurred_at,
                    str(event.get("environment") or "unknown"),
                    payload,
                ),
            )

        return event_id

    async def list_events(
        self,
        *,
        agent_id: str | None = None,
        task_id: str | None = None,
        event_type: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            self._list_events, agent_id, task_id, event_type, limit, offset
        )

    def _list_events(self, agent_id, task_id, event_type, limit, offset):
        if limit < 1 or limit > 5000 or offset < 0:
            raise ValueError(
                "limit must be 1..5000 and offset must be non-negative"
            )

        clauses = []
        values = []

        for column, value in (
            ("agent_id", agent_id),
            ("task_id", task_id),
            ("event_type", event_type),
        ):
            if value is not None:
                clauses.append(f"{column}=?")
                values.append(value)

        where = " WHERE " + " AND ".join(clauses) if clauses else ""

        with self._connect() as db:
            rows = db.execute(
                f"""SELECT payload_json FROM events{where}
                    ORDER BY event_seq LIMIT ? OFFSET ?""",
                (*values, limit, offset),
            ).fetchall()

        return [json.loads(row["payload_json"]) for row in rows]

    async def count_events(self) -> int:
        return await asyncio.to_thread(self._count_events)

    def _count_events(self) -> int:
        with self._connect() as db:
            return int(
                db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            )

    async def get_execution(self, task_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._get_execution, str(task_id))

    def _get_execution(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                """SELECT status,job_id,agent_id,updated_at,detail_json
                   FROM execution_ledger WHERE task_id=?""",
                (task_id,),
            ).fetchone()

        if row is None:
            return None

        return {
            "task_id": task_id,
            "status": row["status"],
            "job_id": row["job_id"],
            "agent_id": row["agent_id"],
            "updated_at": row["updated_at"],
            "detail": json.loads(row["detail_json"]),
        }

    async def claim_execution(
        self, task_id: str, agent_id: str | None = None
    ) -> bool:
        """Claim a new task, or reclaim only a failure explicitly safe to retry."""
        return await asyncio.to_thread(
            self._claim_execution, str(task_id), _optional_str(agent_id)
        )

    def _claim_execution(self, task_id: str, agent_id: str | None) -> bool:
        now = datetime.now(timezone.utc).isoformat()

        with self._connect() as db:
            cursor = db.execute(
                """INSERT OR IGNORE INTO execution_ledger
                   (task_id,status,job_id,agent_id,updated_at,detail_json)
                   VALUES (?, 'dispatching', NULL, ?, ?, '{}')""",
                (task_id, agent_id, now),
            )

            if cursor.rowcount == 1:
                return True

            row = db.execute(
                """SELECT status,job_id,detail_json
                   FROM execution_ledger WHERE task_id=?""",
                (task_id,),
            ).fetchone()

            if row is None or row["job_id"] is not None:
                return False

            detail = json.loads(row["detail_json"])

            if (
                row["status"] != "dispatch_failed"
                or detail.get("safe_to_retry") is not True
            ):
                return False

            updated = db.execute(
                """UPDATE execution_ledger
                   SET status='dispatching',
                       agent_id=COALESCE(?,agent_id),
                       updated_at=?,
                       detail_json='{}'
                   WHERE task_id=?
                     AND status='dispatch_failed'
                     AND job_id IS NULL""",
                (agent_id, now, task_id),
            )

            return updated.rowcount == 1

    async def update_execution(
        self,
        task_id: str,
        *,
        status: str,
        job_id: str | None = None,
        agent_id: str | None = None,
        detail: Mapping[str, object] | None = None,
    ) -> None:
        await asyncio.to_thread(
            self._update_execution,
            str(task_id),
            str(status),
            job_id,
            _optional_str(agent_id),
            dict(detail or {}),
        )

    def _update_execution(
        self, task_id, status, job_id, agent_id, detail
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()

        with self._connect() as db:
            row = db.execute(
                """SELECT status,job_id,agent_id,detail_json
                   FROM execution_ledger WHERE task_id=?""",
                (task_id,),
            ).fetchone()

            if row is not None:
                current_status = row["status"]

                # A completed execution must never be moved backwards.
                if current_status == "completed" and status != "completed":
                    raise ValueError(
                        f"Cannot change completed execution {task_id} "
                        f"to status {status!r}"
                    )

                existing_detail = json.loads(row["detail_json"])
                existing_detail.update(detail)

                effective_job_id = job_id or row["job_id"]
                effective_agent_id = agent_id or row["agent_id"]
            else:
                existing_detail = dict(detail)
                effective_job_id = job_id
                effective_agent_id = agent_id

            db.execute(
                """INSERT INTO execution_ledger
                   (task_id,status,job_id,agent_id,updated_at,detail_json)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(task_id) DO UPDATE SET
                       status=excluded.status,
                       job_id=excluded.job_id,
                       agent_id=excluded.agent_id,
                       updated_at=excluded.updated_at,
                       detail_json=excluded.detail_json""",
                (
                    task_id,
                    status,
                    effective_job_id,
                    effective_agent_id,
                    now,
                    json.dumps(
                        existing_detail,
                        sort_keys=True,
                        separators=(",", ":"),
                        default=str,
                    ),
                ),
            )


def _optional_str(value: object) -> str | None:
    return None if value is None else str(value)