import asyncio
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from voca.clientio.actions import (
    ACTIVATION,
    APPROVE,
    CANCEL,
    CLAIM,
    bind_actions,
    bind_activation,
    bind_claim,
    dispatch,
    dispatch_activation,
    dispatch_claim,
)
from voca.delegation.model import Choice


class Handlers:
    def __init__(self) -> None:
        self.approved: list[tuple[str, str, Choice]] = []
        self.cancelled: list[str] = []

    async def approve(
        self, key: str, request_id: str, choice: Choice
    ) -> dict[str, Any]:
        self.approved.append((key, request_id, choice))
        return {"ok": True}

    async def cancel(self, key: str) -> dict[str, Any]:
        self.cancelled.append(key)
        return {"ok": False, "error": "Поручение уже завершено"}


def run(method: str, payload: str, handlers: Handlers) -> Any:
    return json.loads(
        asyncio.run(dispatch(method, payload, handlers.approve, handlers.cancel))
    )


def test_dispatch_approve() -> None:
    handlers = Handlers()
    payload = '{"tool_call_id":"a","request_id":"p1","choice":"once"}'
    assert run(APPROVE, payload, handlers) == {"ok": True}
    assert handlers.approved == [("a", "p1", "once")]
    assert handlers.cancelled == []


def test_dispatch_cancel() -> None:
    handlers = Handlers()
    text = asyncio.run(
        dispatch(CANCEL, '{"tool_call_id":"a"}', handlers.approve, handlers.cancel)
    )
    assert json.loads(text) == {"ok": False, "error": "Поручение уже завершено"}
    assert "\\u" not in text
    assert handlers.cancelled == ["a"]


def test_dispatch_bad_payload() -> None:
    handlers = Handlers()
    for method, payload in (
        (APPROVE, "не json"),
        (APPROVE, "[]"),
        (APPROVE, '{"request_id":"p1","choice":"once"}'),
        (APPROVE, '{"tool_call_id":"","request_id":"p1","choice":"once"}'),
        (APPROVE, '{"tool_call_id":"a","request_id":"p1","choice":"always"}'),
        (APPROVE, '{"tool_call_id":"a","choice":"once"}'),
        (CANCEL, '{"tool_call_id":1}'),
        ("voca.other", '{"tool_call_id":"a"}'),
    ):
        assert run(method, payload, handlers) == {
            "ok": False,
            "error": "неверный запрос",
        }, payload
    assert handlers.approved == []
    assert handlers.cancelled == []


class Activations:
    def __init__(self) -> None:
        self.modes: list[str] = []

    async def activate(self, mode: str) -> dict[str, Any]:
        self.modes.append(mode)
        return {"ok": True}


class FakeLocal:
    def __init__(self) -> None:
        self.methods: dict[str, Callable[..., Any]] = {}

    def register_rpc_method(self, name: str, handler: Callable[..., Any]) -> None:
        self.methods[name] = handler


class FakeRoom:
    def __init__(self) -> None:
        self.local_participant = FakeLocal()


def test_activation_switches() -> None:
    activations = Activations()
    for payload in ('{"mode":"wait"}', '{"mode":"off"}'):
        text = asyncio.run(dispatch_activation(payload, activations.activate))
        assert json.loads(text) == {"ok": True}
    assert activations.modes == ["wait", "off"]


def test_activation_bad_payload() -> None:
    activations = Activations()
    for payload in (
        "не json",
        "[]",
        "{}",
        '{"mode":"talk"}',
        '{"mode":1}',
        '{"mode":"WAIT"}',
    ):
        text = asyncio.run(dispatch_activation(payload, activations.activate))
        assert json.loads(text) == {"ok": False, "error": "неверный запрос"}, payload
        assert "\\u" not in text
    assert activations.modes == []


def test_bind_activation() -> None:
    activations = Activations()
    room = FakeRoom()
    bind_activation(
        room,  # type: ignore[arg-type]
        activations.activate,
        lambda identity: identity == "user-a",
    )
    assert list(room.local_participant.methods) == [ACTIVATION]
    handler = room.local_participant.methods[ACTIVATION]
    text = asyncio.run(
        handler(SimpleNamespace(payload='{"mode":"wait"}', caller_identity="user-a"))
    )
    assert json.loads(text) == {"ok": True}
    assert activations.modes == ["wait"]


def test_activation_rejects_inactive() -> None:
    activations = Activations()
    room = FakeRoom()
    bind_activation(
        room,  # type: ignore[arg-type]
        activations.activate,
        lambda identity: identity == "user-a",
    )
    handler = room.local_participant.methods[ACTIVATION]
    text = asyncio.run(
        handler(SimpleNamespace(payload='{"mode":"wait"}', caller_identity="user-b"))
    )
    assert json.loads(text) == {"ok": False, "error": "устройство не активно"}
    assert "\\u" not in text
    assert activations.modes == []


def test_actions_reject_inactive() -> None:
    handlers = Handlers()
    room = FakeRoom()
    bind_actions(
        room,  # type: ignore[arg-type]
        handlers.approve,
        handlers.cancel,
        lambda identity: identity == "user-a",
    )
    assert list(room.local_participant.methods) == [APPROVE, CANCEL]
    for method, payload in (
        (APPROVE, '{"tool_call_id":"a","request_id":"p1","choice":"once"}'),
        (CANCEL, '{"tool_call_id":"a"}'),
    ):
        handler = room.local_participant.methods[method]
        text = asyncio.run(
            handler(SimpleNamespace(payload=payload, caller_identity="user-b"))
        )
        assert json.loads(text) == {"ok": False, "error": "устройство не активно"}
    assert handlers.approved == []
    assert handlers.cancelled == []
    handler = room.local_participant.methods[CANCEL]
    text = asyncio.run(
        handler(
            SimpleNamespace(payload='{"tool_call_id":"a"}', caller_identity="user-a")
        )
    )
    assert json.loads(text) == {"ok": False, "error": "Поручение уже завершено"}
    assert handlers.cancelled == ["a"]


class Claims:
    def __init__(self) -> None:
        self.callers: list[str] = []

    def claim(self, caller: str) -> dict[str, Any]:
        self.callers.append(caller)
        return {"ok": True}


def test_claim_dispatch() -> None:
    claims = Claims()
    text = asyncio.run(dispatch_claim("{}", "user-b", claims.claim))
    assert json.loads(text) == {"ok": True}
    assert claims.callers == ["user-b"]
    for payload in ("не json", "[]"):
        text = asyncio.run(dispatch_claim(payload, "user-c", claims.claim))
        assert json.loads(text) == {"ok": False, "error": "неверный запрос"}, payload
    assert claims.callers == ["user-b"]


def test_bind_claim() -> None:
    claims = Claims()
    room = FakeRoom()
    bind_claim(room, claims.claim)  # type: ignore[arg-type]
    assert list(room.local_participant.methods) == [CLAIM]
    assert CLAIM == "voca.claim"
    handler = room.local_participant.methods[CLAIM]
    text = asyncio.run(handler(SimpleNamespace(payload="{}", caller_identity="user-b")))
    assert json.loads(text) == {"ok": True}
    assert claims.callers == ["user-b"]
