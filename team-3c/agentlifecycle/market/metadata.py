"""Task details (title, description, input) stored OFF-chain by Team 3C.

Why (agreed with Team 3A, 16 Nov 2026): Team 3A's contract stores only a
bytes32 ``descriptionHash``; it does not care what the hash is over. Team 3C
owns the marketplace, so Team 3C stores the task details and puts
``sha256(canonical JSON of the details)`` on chain as ``descriptionHash``.

Anyone holding the details can prove they are the ones the creator committed
to: recompute the hash and compare it with the on-chain value. The agent does
exactly that before its LLM reads a description (see ``verify_details``).

The canonical form (MUST be the same everywhere, or hashes will not match):
    json.dumps(details, sort_keys=True, separators=(",", ":"),
               ensure_ascii=False).encode("utf-8")
with ``None`` fields left out. Only Python computes it: the UI sends the
details to our backend, receives the hash, and passes it to createTask.

Results of executed work are stored the same way, keyed by their own
content hash, which the agent anchors on chain with recordArtifact.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal, Iterator

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "team3c.task.v1"
RESULT_SCHEMA_VERSION = "team3c.result.v1"
MAX_INPUT_CHARS = 200_000


class TaskInput(BaseModel):
    """The data the work is done on. Never sent to the LLM."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["text", "csv"]
    content: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)


class TaskDetails(BaseModel):
    """What the creator writes in the UI. Its hash goes on chain."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["team3c.task.v1"] = SCHEMA_VERSION
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    input: TaskInput | None = None
    #: Creator wallet address (informational; the chain records the creator).
    created_by: str | None = None
    #: Lets a creator post two otherwise identical tasks (different hashes).
    salt: str | None = None


class TaskResult(BaseModel):
    """What an agent produced. Its hash goes on chain via recordArtifact."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["team3c.result.v1"] = RESULT_SCHEMA_VERSION
    task_id: str
    agent_id: str
    worker_address: str
    capabilities: list[str]
    outputs: dict[str, Any]
    #: "local" = Team 3C capability handler on our machine (not verifiable
    #: execution). Team 3B verifiable execution is a later integration.
    executed_by: Literal["local"] = "local"
    produced_at: float


def canonical_bytes(model: BaseModel) -> bytes:
    data = model.model_dump(mode="json", exclude_none=True)
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def content_hash(model: BaseModel) -> str:
    """'0x' + sha256 hex of the canonical bytes (fits a bytes32 slot)."""
    return "0x" + hashlib.sha256(canonical_bytes(model)).hexdigest()


def verify_details(details: TaskDetails, expected_hash: str) -> bool:
    """True when ``details`` are exactly what the on-chain hash commits to."""
    return content_hash(details).lower() == str(expected_hash).lower()


class SQLiteTaskDetailsStore:
    """Durable store for task details and agent results (one SQLite file).

    Default file: data/team3c-market.sqlite3 (set TEAM3C_MARKET_DATABASE).
    ``":memory:"`` gives a private in-memory database for tests.
    """

    def __init__(self, database: str | Path = "data/team3c-market.sqlite3") -> None:
        self.database = str(database)
        self._memory = self.database == ":memory:"
        self._uri = (
            f"file:t3c-{uuid.uuid4().hex}?mode=memory&cache=shared"
            if self._memory else self.database
        )
        self._keeper: sqlite3.Connection | None = None
        if self._memory:
            self._keeper = sqlite3.connect(self._uri, uri=True, check_same_thread=False)
        else:
            Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS task_details (
                    description_hash TEXT PRIMARY KEY,
                    canonical_json TEXT NOT NULL,
                    stored_at REAL NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS task_results (
                    content_hash TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    canonical_json TEXT NOT NULL,
                    stored_at REAL NOT NULL)"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_results_task ON task_results(task_id)"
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

    # ------------------------------------------------------------- details
    async def put_details(self, details: TaskDetails) -> str:
        """Store details; returns the descriptionHash to use in createTask."""
        return await asyncio.to_thread(self._put_details, details)

    def _put_details(self, details: TaskDetails) -> str:
        digest = content_hash(details)
        with self._connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO task_details VALUES (?,?,?)",
                (digest, canonical_bytes(details).decode("utf-8"), time.time()),
            )
        return digest

    async def get_details(self, description_hash: str) -> TaskDetails | None:
        """Details for an on-chain descriptionHash, or None if unknown.

        The stored bytes are re-hashed; a mismatch (tampered row) raises
        ValueError instead of returning wrong text.
        """
        return await asyncio.to_thread(self._get_details, description_hash)

    def _get_details(self, description_hash: str) -> TaskDetails | None:
        key = str(description_hash).lower()
        with self._connect() as db:
            row = db.execute(
                "SELECT canonical_json FROM task_details WHERE description_hash=?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        details = TaskDetails.model_validate_json(row["canonical_json"])
        if not verify_details(details, key):
            raise ValueError(f"Stored details do not match hash {key}")
        return details

    # ------------------------------------------------------------- results
    async def put_result(self, result: TaskResult) -> str:
        """Store an agent's result; returns its content hash (0x + sha256)."""
        return await asyncio.to_thread(self._put_result, result)

    def _put_result(self, result: TaskResult) -> str:
        digest = content_hash(result)
        with self._connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO task_results VALUES (?,?,?,?,?)",
                (digest, result.task_id.lower(), result.agent_id,
                 canonical_bytes(result).decode("utf-8"), time.time()),
            )
        return digest

    async def get_result(self, result_hash: str) -> TaskResult | None:
        return await asyncio.to_thread(self._get_result, result_hash)

    def _get_result(self, result_hash: str) -> TaskResult | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT canonical_json FROM task_results WHERE content_hash=?",
                (str(result_hash).lower(),),
            ).fetchone()
        return None if row is None else TaskResult.model_validate_json(row["canonical_json"])

    async def results_for_task(self, task_id: str) -> list[tuple[str, TaskResult]]:
        return await asyncio.to_thread(self._results_for_task, task_id)

    def _results_for_task(self, task_id: str) -> list[tuple[str, TaskResult]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT content_hash, canonical_json FROM task_results "
                "WHERE task_id=? ORDER BY stored_at",
                (str(task_id).lower(),),
            ).fetchall()
        return [
            (row["content_hash"], TaskResult.model_validate_json(row["canonical_json"]))
            for row in rows
        ]
