import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from livekit import rtc

from voca.clientio.browser import (
    BAD_ANSWER,
    GONE,
    NO_ANSWER,
    NOT_LINKED,
    BrowserError,
    BrowserRpc,
)


class FakeRoom:
    def __init__(self, answer: str = '{"ok": true}', error: Exception | None = None):
        self.answer = answer
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.local_participant = SimpleNamespace(perform_rpc=self.perform_rpc)

    async def perform_rpc(self, **kwargs: Any) -> str:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.answer


def browser(room: FakeRoom, linked: bool = True) -> BrowserRpc:
    participant = SimpleNamespace(identity="user-phone")
    return BrowserRpc(room, lambda: participant if linked else None)  # type: ignore[arg-type]


def test_not_linked() -> None:
    room = FakeRoom()
    port = browser(room, linked=False)
    assert port.connected() is False
    with pytest.raises(BrowserError, match=NOT_LINKED):
        asyncio.run(port.mute())
    assert room.calls == []


def test_mute_sends_request() -> None:
    room = FakeRoom()
    port = browser(room)
    assert port.connected() is True
    asyncio.run(port.mute())
    assert len(room.calls) == 1
    call = room.calls[0]
    assert call["destination_identity"] == "user-phone"
    assert call["method"] == "voca.microphone"
    assert json.loads(call["payload"]) == {"enabled": False}
    assert call["response_timeout"] == 5.0


def test_leave_sends_request() -> None:
    room = FakeRoom()
    asyncio.run(browser(room).leave())
    assert room.calls[0]["method"] == "voca.leave"
    assert json.loads(room.calls[0]["payload"]) == {}


def test_answer_error() -> None:
    room = FakeRoom(answer='{"ok": false, "error": "x"}')
    with pytest.raises(BrowserError) as caught:
        asyncio.run(browser(room).mute())
    assert str(caught.value) == "x"


def test_bad_answer() -> None:
    for answer in (
        "не json",
        "[]",
        "{}",
        '{"ok": "yes"}',
        '{"ok": false}',
        '{"ok": false, "error": ""}',
        '{"ok": false, "error": 1}',
    ):
        with pytest.raises(BrowserError) as caught:
            asyncio.run(browser(FakeRoom(answer=answer)).mute())
        assert str(caught.value) == BAD_ANSWER, answer


def test_timeout() -> None:
    for code in (1501, 1502):
        room = FakeRoom(error=rtc.RpcError(code, "timeout"))
        with pytest.raises(BrowserError) as caught:
            asyncio.run(browser(room).mute())
        assert str(caught.value) == NO_ANSWER


def test_gone() -> None:
    room = FakeRoom(error=rtc.RpcError(1503, "gone"))
    asyncio.run(browser(room).leave())
    with pytest.raises(BrowserError) as caught:
        asyncio.run(browser(room).mute())
    assert str(caught.value) == GONE


def test_other_rpc_error() -> None:
    room = FakeRoom(error=rtc.RpcError(1400, "unsupported"))
    with pytest.raises(BrowserError) as caught:
        asyncio.run(browser(room).mute())
    assert str(caught.value) == "ошибка RPC 1400: unsupported"
