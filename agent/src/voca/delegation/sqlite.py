import asyncio
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from voca.delegation.danger import Danger
from voca.delegation.events import (
    NEXT,
    Event,
    EventKind,
    EventState,
    closed_reason,
    open_question,
    open_request,
)
from voca.delegation.model import Task, TaskStatus
from voca.delegation.ports import Step
from voca.delegation.sse import STEPS_KEPT

SCHEMA_VERSION = 7
MIGRATIONS = (
    Path(__file__).parent / "migrations" / "001-tasks.sql",
    Path(__file__).parent / "migrations" / "002-stop-reason.sql",
    Path(__file__).parent / "migrations" / "003-events.sql",
    Path(__file__).parent / "migrations" / "004-input.sql",
    Path(__file__).parent / "migrations" / "005-steps.sql",
    Path(__file__).parent / "migrations" / "006-question.sql",
    Path(__file__).parent / "migrations" / "007-agent.sql",
)
COLUMNS = (
    "tool_call_id, text, status, run_id, result, error, "
    "created_at, delivered_at, stop_requested_at, approval, stop_reason, input, "
    "question, agent"
)
EVENT_COLUMNS = "id, tool_call_id, kind, request_id, danger, state, created_at, updated_at, closed_reason"


class TaskStoreError(Exception):
    pass


def user_version(db: sqlite3.Connection) -> int:
    version: int = db.execute("PRAGMA user_version").fetchone()[0]
    return version


def dump_approval(task: Task) -> str | None:
    if task.approval is None:
        return None
    return json.dumps(task.approval, ensure_ascii=False)


def dump_question(task: Task) -> str | None:
    if task.question is None:
        return None
    return json.dumps(task.question, ensure_ascii=False)


def task_of(row: tuple[Any, ...]) -> Task:
    approval = row[9]
    return Task(
        tool_call_id=row[0],
        text=row[1],
        status=TaskStatus(row[2]),
        run_id=row[3],
        result=row[4],
        error=row[5],
        created_at=row[6],
        delivered_at=row[7],
        stop_requested_at=row[8],
        approval=None if approval is None else json.loads(approval),
        stop_reason=row[10],
        input=row[11],
        question=None if row[12] is None else json.loads(row[12]),
        agent=row[13],
    )


def event_of(row: tuple[Any, ...]) -> Event:
    danger = row[4]
    return Event(
        id=row[0],
        tool_call_id=row[1],
        kind=EventKind(row[2]),
        request_id=row[3],
        danger=None if danger is None else Danger(danger),
        state=EventState(row[5]),
        created_at=row[6],
        updated_at=row[7],
        closed_reason=row[8],
    )


class SqliteTaskRepository:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.lock = asyncio.Lock()

    @classmethod
    def open(cls, path: Path) -> "SqliteTaskRepository":
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600))
        db = sqlite3.connect(path, timeout=5, autocommit=True, check_same_thread=False)
        try:
            version = user_version(db)
            if version > SCHEMA_VERSION:
                raise TaskStoreError(
                    f"схема базы задач новее приложения: user_version {version} > {SCHEMA_VERSION}"
                )
            if db.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
                raise TaskStoreError("не включается WAL")
            db.execute("BEGIN IMMEDIATE")
            try:
                version = user_version(db)
                if version > SCHEMA_VERSION:
                    raise TaskStoreError(
                        f"схема базы задач новее приложения: user_version {version} > {SCHEMA_VERSION}"
                    )
                for step in range(version, SCHEMA_VERSION):
                    db.executescript(MIGRATIONS[step].read_text(encoding="utf-8"))
                if version < SCHEMA_VERSION:
                    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        except BaseException:
            db.close()
            raise
        os.chmod(path, 0o600)
        return cls(db)

    def close(self) -> None:
        self.db.close()

    def _insert(self, task: Task) -> tuple[Task, bool]:
        cursor = self.db.execute(
            f"INSERT INTO tasks ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(tool_call_id) DO NOTHING",
            (
                task.tool_call_id,
                task.text,
                task.status.value,
                task.run_id,
                task.result,
                task.error,
                task.created_at,
                task.delivered_at,
                task.stop_requested_at,
                dump_approval(task),
                task.stop_reason,
                task.input,
                dump_question(task),
                task.agent,
            ),
        )
        if cursor.rowcount == 0:
            existing = self._get(task.tool_call_id)
            assert existing is not None
            return existing, False
        return task, True

    def _save(self, task: Task, at: float, event: Event | None) -> None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "UPDATE tasks SET status = ?, run_id = ?, result = ?, error = ?, "
                "delivered_at = ?, stop_requested_at = ?, approval = ?, question = ?, "
                "stop_reason = ? "
                "WHERE tool_call_id = ?",
                (
                    task.status.value,
                    task.run_id,
                    task.result,
                    task.error,
                    task.delivered_at,
                    task.stop_requested_at,
                    dump_approval(task),
                    dump_question(task),
                    task.stop_reason,
                    task.tool_call_id,
                ),
            )
            if event is not None:
                self.db.execute(
                    "INSERT INTO events (tool_call_id, kind, request_id, danger, state, "
                    "created_at, updated_at, closed_reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(tool_call_id, kind, request_id) DO UPDATE SET "
                    "state = 'arrived', closed_reason = NULL, "
                    "updated_at = excluded.updated_at "
                    "WHERE events.kind = 'question' AND events.state = 'closed'",
                    (
                        event.tool_call_id,
                        event.kind.value,
                        event.request_id,
                        None if event.danger is None else event.danger.value,
                        event.state.value,
                        event.created_at,
                        event.updated_at,
                        event.closed_reason,
                    ),
                )
            if not task.is_open and task.delivered_at is not None:
                self.db.execute(
                    "UPDATE events SET state = 'closed', closed_reason = ?, updated_at = ? "
                    "WHERE tool_call_id = ? AND kind IN ('result', 'failure') "
                    "AND state != 'closed'",
                    (closed_reason(task), at, task.tool_call_id),
                )
            current = open_request(task)
            self.db.execute(
                "UPDATE events SET state = 'closed', closed_reason = 'resolved', updated_at = ? "
                "WHERE tool_call_id = ? AND kind = 'approval' AND state != 'closed' "
                "AND (? IS NULL OR request_id != ?)",
                (at, task.tool_call_id, current, current),
            )
            asked = open_question(task)
            self.db.execute(
                "UPDATE events SET state = 'closed', closed_reason = 'resolved', updated_at = ? "
                "WHERE tool_call_id = ? AND kind = 'question' AND state != 'closed' "
                "AND (? IS NULL OR request_id != ?)",
                (at, task.tool_call_id, asked, asked),
            )
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def _advance(self, event_id: int, state: EventState, at: float) -> bool:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                f"SELECT {EVENT_COLUMNS} FROM events WHERE id = ?", (event_id,)
            ).fetchone()
            changed = row is not None and state in NEXT[event_of(row).state]
            if changed:
                self.db.execute(
                    "UPDATE events SET state = ?, updated_at = ? WHERE id = ?",
                    (state.value, at, event_id),
                )
            self.db.execute("COMMIT")
            return changed
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def _close_request(
        self, tool_call_id: str, request_id: str, reason: str, at: float
    ) -> None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "UPDATE events SET state = 'closed', closed_reason = ?, updated_at = ? "
                "WHERE tool_call_id = ? AND kind = 'approval' AND request_id = ? "
                "AND (state != 'closed' OR closed_reason = 'resolved')",
                (reason, at, tool_call_id, request_id),
            )
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def _add_step(self, key: str, step: Step) -> None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "INSERT INTO steps (tool_call_id, seq, kind, tool, preview, error, at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(tool_call_id, seq) DO NOTHING",
                (
                    key,
                    step.seq,
                    step.kind,
                    step.tool,
                    step.preview,
                    None if step.error is None else int(step.error),
                    step.at,
                ),
            )
            self.db.execute(
                "DELETE FROM steps WHERE tool_call_id = ? AND seq NOT IN "
                "(SELECT seq FROM steps WHERE tool_call_id = ? ORDER BY seq DESC LIMIT ?)",
                (key, key, STEPS_KEPT),
            )
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def _steps(self, key: str) -> list[Step]:
        rows = self.db.execute(
            "SELECT seq, kind, tool, preview, error, at FROM steps "
            "WHERE tool_call_id = ? ORDER BY seq",
            (key,),
        )
        return [
            Step(
                seq=row[0],
                kind=row[1],
                tool=row[2],
                preview=row[3],
                error=None if row[4] is None else bool(row[4]),
                at=row[5],
            )
            for row in rows
        ]

    def _get(self, key: str) -> Task | None:
        row = self.db.execute(
            f"SELECT {COLUMNS} FROM tasks WHERE tool_call_id = ?", (key,)
        ).fetchone()
        return None if row is None else task_of(row)

    def _select(self, where_order: str) -> list[Task]:
        rows = self.db.execute(f"SELECT {COLUMNS} FROM tasks {where_order}")
        return [task_of(row) for row in rows]

    async def insert(self, task: Task) -> tuple[Task, bool]:
        async with self.lock:
            return await asyncio.to_thread(self._insert, task)

    async def save(self, task: Task, at: float, event: Event | None = None) -> None:
        async with self.lock:
            await asyncio.to_thread(self._save, task, at, event)

    async def get(self, key: str) -> Task | None:
        async with self.lock:
            return await asyncio.to_thread(self._get, key)

    async def list_open(self) -> list[Task]:
        async with self.lock:
            return await asyncio.to_thread(
                self._select,
                "WHERE status IN ('queued', 'running', 'waiting_approval', 'waiting_answer', "
                "'unknown') "
                "ORDER BY created_at",
            )

    async def list_undelivered(self) -> list[Task]:
        async with self.lock:
            return await asyncio.to_thread(
                self._select,
                "WHERE status IN ('succeeded', 'failed') AND delivered_at IS NULL "
                "ORDER BY created_at",
            )

    async def list_all(self) -> list[Task]:
        async with self.lock:
            return await asyncio.to_thread(self._select, "ORDER BY created_at DESC")

    def _events(self, open_only: bool) -> list[Event]:
        where = "WHERE state != 'closed' " if open_only else ""
        rows = self.db.execute(
            f"SELECT {EVENT_COLUMNS} FROM events {where}ORDER BY created_at, id"
        )
        return [event_of(row) for row in rows]

    async def list_events(self, open_only: bool) -> list[Event]:
        async with self.lock:
            return await asyncio.to_thread(self._events, open_only)

    async def advance_event(self, event_id: int, state: EventState, at: float) -> bool:
        async with self.lock:
            return await asyncio.to_thread(self._advance, event_id, state, at)

    async def close_request(
        self, tool_call_id: str, request_id: str, reason: str, at: float
    ) -> None:
        async with self.lock:
            await asyncio.to_thread(
                self._close_request, tool_call_id, request_id, reason, at
            )

    async def add_step(self, key: str, step: Step) -> None:
        async with self.lock:
            await asyncio.to_thread(self._add_step, key, step)

    async def list_steps(self, key: str) -> list[Step]:
        async with self.lock:
            return await asyncio.to_thread(self._steps, key)
