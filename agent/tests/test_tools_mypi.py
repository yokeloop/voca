import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from livekit.agents import ToolError

from voca.tools.mypi import INBOX_NEEDED, MYPI_FAILED, MYPI_REFUSED, Mypi


def task(n: int, *, terminal: bool = False) -> dict[str, Any]:
    return {
        "key": f"VOCA-{n}",
        "project": "yokeloop/voca",
        "number": n,
        "title": f"Задача {n}",
        "parent": None,
        "status": "merged" if terminal else "in_progress",
        "isTerminal": terminal,
        "createdAt": "2026-12-01T10:00:00Z",
        "updatedAt": "2026-12-02T10:00:00Z",
    }


TASKS = [task(n, terminal=n == 3) for n in range(1, 13)]
EVENT = {
    "id": 1,
    "from": "VOCA-64",
    "to": "global",
    "kind": "message",
    "text": "Готово. " * 60,
    "createdAt": "2026-12-02T09:00:00Z",
    "deliveredAt": None,
}


def envelope(data: Any) -> httpx.Response:
    return httpx.Response(200, json={"apiVersion": 1, "data": data})


def server(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v1/tasks":
        return envelope({"items": TASKS, "next": None})
    if request.url.path == "/v1/tasks/VOCA-63":
        return envelope(task(63))
    return envelope({"items": [EVENT], "next": None})


def mypi(
    handler: Callable[[httpx.Request], httpx.Response] = server, inbox_to: str = ""
) -> tuple[Mypi, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = httpx.AsyncClient(
        base_url="http://mypi.example:8737", transport=httpx.MockTransport(record)
    )
    return Mypi(client, inbox_to), requests


def test_only_get_routes() -> None:
    tool, requests = mypi(inbox_to="global")

    async def main() -> None:
        await tool.task_list("voca", None)
        await tool.task_show("VOCA-63")
        await tool.inbox(None, None)

    asyncio.run(main())
    assert {request.method for request in requests} == {"GET"}
    assert {request.url.path for request in requests} == {
        "/v1/tasks",
        "/v1/tasks/VOCA-63",
        "/v1/events",
    }


def test_task_list_upper_and_open() -> None:
    tool, requests = mypi()
    output = asyncio.run(tool.task_list("voca", None))
    params = requests[0].url.params
    assert params["project"] == "VOCA"
    assert params["limit"] == "50"
    assert "status" not in params
    assert len(output["tasks"]) == 10
    assert set(output["tasks"][0]) == {"key", "title", "status"}
    assert "VOCA-3" not in [item["key"] for item in output["tasks"]]
    assert output["count"] == 11


def test_task_list_status() -> None:
    tool, requests = mypi()
    output = asyncio.run(tool.task_list(None, "in_progress"))
    assert requests[0].url.params["status"] == "in_progress"
    assert "project" not in requests[0].url.params
    assert output["count"] == 12


def test_task_show() -> None:
    tool, requests = mypi()
    output = asyncio.run(tool.task_show("voca-63"))
    assert requests[0].url.path == "/v1/tasks/VOCA-63"
    assert output == {
        "key": "VOCA-63",
        "title": "Задача 63",
        "status": "in_progress",
        "project": "yokeloop/voca",
        "parent": None,
        "updated_at": "2026-12-02T10:00:00Z",
    }


def test_refused_and_failed() -> None:
    for status, message in (
        (400, MYPI_REFUSED),
        (401, MYPI_FAILED),
        (500, MYPI_FAILED),
    ):
        tool, _ = mypi(lambda _, status=status: httpx.Response(status, json={}))
        with pytest.raises(ToolError) as error:
            asyncio.run(tool.task_show("VOCA-1"))
        assert error.value.message == message


def test_inbox_recipient() -> None:
    tool, requests = mypi()
    asyncio.run(tool.inbox("VOCA", None))
    assert requests[-1].url.params["to"] == "VOCA"
    tool, requests = mypi(inbox_to="global")
    asyncio.run(tool.inbox(None, None))
    assert requests[-1].url.params["to"] == "global"
    tool, requests = mypi()
    with pytest.raises(ToolError) as error:
        asyncio.run(tool.inbox(None, None))
    assert error.value.message == INBOX_NEEDED
    assert requests == []


def test_inbox_limit_and_delivered() -> None:
    tool, requests = mypi(inbox_to="global")

    async def main() -> dict[str, Any]:
        output = await tool.inbox(None, None)
        await tool.inbox(None, 50)
        await tool.inbox(None, 0)
        return output

    output = asyncio.run(main())
    assert [request.url.params["delivered"] for request in requests] == ["false"] * 3
    assert [request.url.params["limit"] for request in requests] == ["5", "20", "1"]
    (event,) = output["events"]
    assert event["from"] == "VOCA-64"
    assert len(event["text"]) <= 300
    assert event["created_at"] == "2026-12-02T09:00:00Z"
