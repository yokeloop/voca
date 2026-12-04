from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from voca.delegation.events import Event, EventState
from voca.delegation.model import Task, TaskStatus


class DelegationError(Exception):
    pass


class Rejected(DelegationError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class OutcomeUnknown(DelegationError):
    pass


class RunNotFound(DelegationError):
    pass


class ApprovalNotActive(DelegationError):
    pass


class Unavailable(DelegationError):
    pass


class TaskNotFound(DelegationError):
    pass


class TaskNotOpen(DelegationError):
    pass


class NotSteerable(DelegationError):
    pass


@dataclass(frozen=True)
class RunState:
    run_id: str
    status: TaskStatus
    result: str | None = None
    error: str | None = None
    approval: dict[str, Any] | None = None
    question: dict[str, Any] | None = None
    admission: dict[str, Any] | None = None


@dataclass(frozen=True)
class Step:
    seq: int
    kind: str
    tool: str | None
    preview: str
    error: bool | None
    at: float


class TaskRepository(Protocol):
    async def insert(self, task: Task) -> tuple[Task, bool]: ...

    async def save(self, task: Task, at: float, event: Event | None = None) -> None: ...

    async def get(self, key: str) -> Task | None: ...

    async def list_open(self) -> list[Task]: ...

    async def list_undelivered(self) -> list[Task]: ...

    async def list_all(self) -> list[Task]: ...

    async def list_events(self, open_only: bool) -> list[Event]: ...

    async def advance_event(
        self, event_id: int, state: EventState, at: float
    ) -> bool: ...

    async def close_request(
        self, tool_call_id: str, request_id: str, reason: str, at: float
    ) -> None: ...

    async def add_step(self, key: str, step: Step) -> None: ...

    async def list_steps(self, key: str) -> list[Step]: ...


class DelegationBackend(Protocol):
    async def create_run(self, key: str, text: str) -> str: ...

    async def get_run(self, run_id: str, stop_reason: str | None) -> RunState: ...

    async def stop(self, run_id: str, reason: str) -> RunState | None: ...

    async def approve(
        self, run_id: str, choice: Literal["once", "deny"], approval: dict[str, Any]
    ) -> None: ...

    async def resolve_unknown(self, run_id: str, admission: dict[str, Any]) -> None: ...

    async def steer(self, run_id: str, text: str) -> None: ...

    async def clarify(
        self, run_id: str, question: dict[str, Any], answer: str
    ) -> None: ...

    def events(
        self, run_id: str, last_seq: int | None
    ) -> AsyncIterator[dict[str, Any]]: ...

    async def aclose(self) -> None: ...
