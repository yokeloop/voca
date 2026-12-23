import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from voca.config import DelegationAgent
from voca.delegation.a2a import EXT, A2ABackend, connect, map_task
from voca.delegation.model import TaskStatus
from voca.delegation.ports import (
    ApprovalNotActive,
    NotSteerable,
    OutcomeUnknown,
    Rejected,
    RunNotFound,
    RunState,
)

Handler = Callable[[httpx.Request], httpx.Response]
URL = "https://h.example/a2a"


def backend(handler: Handler) -> tuple[A2ABackend, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = A2ABackend("hermes", URL, "k", transport=httpx.MockTransport(record))
    return client, requests


def reply(status: int, body: Any = None) -> Handler:
    return lambda _: httpx.Response(status, json=body)


def result(value: Any) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        rid = json.loads(request.content)["id"]
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rid, "result": value})

    return handler


def rpc_error(code: int, data: Any = None) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        rid = json.loads(request.content)["id"]
        error: dict[str, Any] = {"code": code, "message": "x"}
        if data is not None:
            error["data"] = data
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rid, "error": error})

    return handler


def fail(error: type[httpx.TransportError]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error("boom", request=request)

    return handler


async def closing[T](client: A2ABackend, call: Any) -> T:
    try:
        result: T = await call
        return result
    finally:
        await client.aclose()


def sent(request: httpx.Request) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(request.content)
    return body


def task(state: str, **fields: Any) -> dict[str, Any]:
    status: dict[str, Any] = {"state": state, "timestamp": "2026-12-23T10:00:00Z"}
    if "message" in fields:
        status["message"] = fields.pop("message")
    return {"id": "r", "contextId": "c", "status": status, **fields}


def said(text: str, *data: dict[str, Any], metadata: Any = None) -> dict[str, Any]:
    message: dict[str, Any] = {
        "messageId": "r:m",
        "role": "ROLE_AGENT",
        "parts": [{"text": text}, *({"data": item} for item in data)],
    }
    if metadata is not None:
        message["metadata"] = metadata
    return message


def test_create_run_request() -> None:
    client, requests = backend(
        result({"task": {"id": "run_1", "status": {"state": "TASK_STATE_SUBMITTED"}}})
    )
    run_id = asyncio.run(closing(client, client.create_run("key-1", "сделай")))
    assert run_id == "run_1"
    (request,) = requests
    assert request.method == "POST"
    assert str(request.url) == URL
    assert request.headers["Authorization"] == "Bearer k"
    assert request.headers["A2A-Version"] == "1.0"
    assert request.headers["A2A-Extensions"] == EXT
    body = sent(request)
    assert body["jsonrpc"] == "2.0"
    assert body["method"] == "SendMessage"
    assert isinstance(body["id"], str) and body["id"]
    assert body["params"] == {
        "message": {
            "messageId": "key-1",
            "contextId": "key-1",
            "role": "ROLE_USER",
            "parts": [{"text": "сделай"}],
        },
        "configuration": {"returnImmediately": True},
    }


@pytest.mark.parametrize(
    ("handler", "reason"),
    [
        (reply(400), "400"),
        (reply(401), "401"),
        (reply(503), "503"),
        (rpc_error(-32102, {"status": 503, "code": "busy"}), "503 busy"),
        (fail(httpx.ConnectError), "connect"),
        (fail(httpx.ConnectTimeout), "connect"),
    ],
)
def test_create_run_rejected(handler: Handler, reason: str) -> None:
    client, _ = backend(handler)
    with pytest.raises(Rejected) as caught:
        asyncio.run(closing(client, client.create_run("k", "t")))
    assert caught.value.reason == reason


@pytest.mark.parametrize(
    "handler",
    [
        reply(500),
        rpc_error(-32603),
        fail(httpx.ReadTimeout),
        result({"task": {}}),
        reply(200, ["not", "an", "object"]),
        reply(200, {"jsonrpc": "2.0", "id": "x"}),
    ],
)
def test_create_run_outcome_unknown(handler: Handler) -> None:
    client, _ = backend(handler)
    with pytest.raises(OutcomeUnknown):
        asyncio.run(closing(client, client.create_run("k", "t")))


APPROVAL = {
    "kind": "approval",
    "request_id": "p1",
    "execution_generation": 3,
    "description": "d",
    "command": "rm -r x",
    "choices": ["once", "deny"],
}
CLARIFY = {
    "kind": "clarify",
    "request_id": "q1",
    "execution_generation": 1,
    "question": "Какой?",
    "choices": ["A", "B"],
    "multi_select": False,
}


@pytest.mark.parametrize(
    ("value", "stop_reason", "expected"),
    [
        (task("TASK_STATE_SUBMITTED"), None, RunState("r", TaskStatus.RUNNING)),
        (task("TASK_STATE_WORKING"), "timeout", RunState("r", TaskStatus.RUNNING)),
        (
            task("TASK_STATE_INPUT_REQUIRED", message=said("d: rm -r x", APPROVAL)),
            None,
            RunState(
                "r",
                TaskStatus.WAITING_APPROVAL,
                approval={k: v for k, v in APPROVAL.items() if k != "kind"},
            ),
        ),
        (
            task(
                "TASK_STATE_INPUT_REQUIRED",
                message=said("d: rm -r x", metadata={EXT: APPROVAL}),
            ),
            None,
            RunState(
                "r",
                TaskStatus.WAITING_APPROVAL,
                approval={k: v for k, v in APPROVAL.items() if k != "kind"},
            ),
        ),
        (
            task("TASK_STATE_INPUT_REQUIRED", message=said("Какой?", CLARIFY)),
            None,
            RunState(
                "r",
                TaskStatus.WAITING_ANSWER,
                question={k: v for k, v in CLARIFY.items() if k != "kind"},
            ),
        ),
        (
            task(
                "TASK_STATE_COMPLETED",
                artifacts=[
                    {"artifactId": "a", "parts": [{"text": "раз"}]},
                    {"artifactId": "b", "parts": [{"text": "два"}, {"data": {}}]},
                ],
            ),
            None,
            RunState("r", TaskStatus.SUCCEEDED, result="раз\nдва"),
        ),
        (
            task("TASK_STATE_COMPLETED", message=said("готово")),
            None,
            RunState("r", TaskStatus.SUCCEEDED, result="готово"),
        ),
        (
            task("TASK_STATE_COMPLETED"),
            None,
            RunState("r", TaskStatus.SUCCEEDED, result=""),
        ),
        (
            task("TASK_STATE_FAILED", message=said("boom")),
            None,
            RunState("r", TaskStatus.FAILED, error="boom"),
        ),
        (
            task("TASK_STATE_FAILED"),
            None,
            RunState("r", TaskStatus.FAILED, error="failed"),
        ),
        (
            task("TASK_STATE_REJECTED", message=said("нет")),
            None,
            RunState("r", TaskStatus.FAILED, error="нет"),
        ),
        (
            task("TASK_STATE_REJECTED"),
            None,
            RunState("r", TaskStatus.FAILED, error="rejected"),
        ),
        (
            task("TASK_STATE_AUTH_REQUIRED"),
            None,
            RunState("r", TaskStatus.FAILED, error="auth required"),
        ),
        (
            task("TASK_STATE_CANCELED"),
            "user",
            RunState("r", TaskStatus.FAILED, error="cancelled"),
        ),
        (
            task("TASK_STATE_CANCELED"),
            "timeout",
            RunState("r", TaskStatus.FAILED, error="timeout"),
        ),
        (
            task("TASK_STATE_CANCELED"),
            None,
            RunState("r", TaskStatus.FAILED, error="interrupted by gateway restart"),
        ),
    ],
)
def test_map_task_all_states(
    value: dict[str, Any], stop_reason: str | None, expected: RunState
) -> None:
    assert map_task(value, stop_reason) == expected


def test_map_task_unknown_state() -> None:
    with pytest.raises(OutcomeUnknown):
        map_task(task("TASK_STATE_TELEPORTED"), None)
    with pytest.raises(OutcomeUnknown):
        map_task({"id": "r"}, None)


def clarify_task(question: str, choices: list[str]) -> dict[str, Any]:
    data = {**CLARIFY, "question": question, "choices": choices}
    return task("TASK_STATE_INPUT_REQUIRED", message=said(question, data))


def test_map_task_clarify_cleanup() -> None:
    state = map_task(
        clarify_task(
            'Какой цвет выбрать: красный или синий?\nReply "skip" to skip '
            "this question.",
            ["красный (Recommended)", "синий"],
        ),
        None,
    )
    assert state.status == TaskStatus.WAITING_ANSWER
    assert state.question == {
        "request_id": "q1",
        "execution_generation": 1,
        "question": "Какой цвет выбрать: красный или синий?",
        "choices": ["красный", "синий"],
        "multi_select": False,
    }
    plain = map_task(clarify_task("Какой цвет выбрать?", []), None)
    assert plain.question is not None
    assert plain.question["question"] == "Какой цвет выбрать?"
    lines = map_task(
        clarify_task(
            "Какой цвет выбрать?\nКрасный или синий?",
            ["красный (Recommended) или нет", "синий"],
        ),
        None,
    )
    assert lines.question is not None
    assert lines.question["question"] == "Какой цвет выбрать?\nКрасный или синий?"
    assert lines.question["choices"] == ["красный (Recommended) или нет", "синий"]


def test_map_task_plain_question() -> None:
    state = map_task(
        task("TASK_STATE_INPUT_REQUIRED", message=said("Какой цвет?")), None
    )
    assert state == RunState(
        "r",
        TaskStatus.WAITING_ANSWER,
        question={
            "request_id": "r:m",
            "question": "Какой цвет?",
            "choices": [],
            "multi_select": False,
        },
    )
    bare = map_task(task("TASK_STATE_INPUT_REQUIRED"), None)
    assert bare.question is not None
    assert bare.question["request_id"] == "r:2026-12-23T10:00:00Z"


def test_get_run_not_found() -> None:
    client, requests = backend(rpc_error(-32001))
    with pytest.raises(RunNotFound):
        asyncio.run(closing(client, client.get_run("run_1", None)))
    assert sent(requests[0])["method"] == "GetTask"
    assert sent(requests[0])["params"] == {"id": "run_1"}
    client, _ = backend(reply(500))
    with pytest.raises(OutcomeUnknown):
        asyncio.run(closing(client, client.get_run("run_1", None)))
    client, _ = backend(result({"task": task("TASK_STATE_WORKING")}))
    state = asyncio.run(closing(client, client.get_run("run_1", None)))
    assert state == RunState("r", TaskStatus.RUNNING)


def test_stop_responses() -> None:
    client, requests = backend(result(task("TASK_STATE_WORKING")))
    assert asyncio.run(closing(client, client.stop("run_1", "timeout"))) is None
    assert sent(requests[0])["method"] == "CancelTask"
    assert sent(requests[0])["params"] == {"id": "run_1"}
    client, _ = backend(result(task("TASK_STATE_CANCELED")))
    assert asyncio.run(closing(client, client.stop("run_1", "timeout"))) == RunState(
        "r", TaskStatus.FAILED, error="timeout"
    )
    client, _ = backend(rpc_error(-32002))
    assert asyncio.run(closing(client, client.stop("run_1", "user"))) is None
    client, _ = backend(rpc_error(-32001))
    with pytest.raises(RunNotFound):
        asyncio.run(closing(client, client.stop("run_1", "user")))
    client, _ = backend(reply(500))
    with pytest.raises(OutcomeUnknown):
        asyncio.run(closing(client, client.stop("run_1", "user")))


def test_approve_request_and_errors() -> None:
    client, requests = backend(result({"task": task("TASK_STATE_WORKING")}))
    asyncio.run(closing(client, client.approve("run_1", "deny", {"request_id": "p1"})))
    body = sent(requests[0])
    assert body["method"] == "SendMessage"
    message = body["params"]["message"]
    assert message["taskId"] == "run_1"
    assert message["role"] == "ROLE_USER"
    assert message["extensions"] == [EXT]
    assert message["parts"] == [
        {"data": {"kind": "approval", "request_id": "p1", "choice": "deny"}}
    ]
    for handler, error in (
        (rpc_error(-32100), ApprovalNotActive),
        (rpc_error(-32102, {"status": 400, "code": "bad"}), Rejected),
        (reply(400), Rejected),
        (reply(500), OutcomeUnknown),
        (rpc_error(-32603), OutcomeUnknown),
    ):
        client, _ = backend(handler)
        with pytest.raises(error):
            asyncio.run(
                closing(client, client.approve("run_1", "once", {"request_id": "p1"}))
            )


QUESTION = {
    "request_id": "q1",
    "execution_generation": 1,
    "question": "Какой цвет выбрать?",
    "choices": ["красный", "синий"],
    "multi_select": False,
    "asked_at": 5.0,
}


def test_clarify_data_and_plain() -> None:
    client, requests = backend(result({"task": task("TASK_STATE_WORKING")}))

    async def main() -> None:
        await client.clarify("run_1", QUESTION, "синий")
        plain = {"request_id": "r:m", "question": "Какой?", "choices": []}
        await client.clarify("run_1", plain, "синий")
        await client.aclose()

    asyncio.run(main())
    data, text = (sent(request)["params"]["message"] for request in requests)
    assert data["taskId"] == "run_1"
    assert data["extensions"] == [EXT]
    assert data["parts"] == [
        {"data": {"kind": "clarify", "request_id": "q1", "answer": "синий"}}
    ]
    assert text["taskId"] == "run_1"
    assert text["parts"] == [{"text": "синий"}]


@pytest.mark.parametrize(
    ("handler", "error"),
    [
        (result({"task": task("TASK_STATE_WORKING")}), None),
        (rpc_error(-32101), NotSteerable),
        (rpc_error(-32001), RunNotFound),
        (rpc_error(-32102, {"status": 409, "code": "x"}), Rejected),
        (reply(400), Rejected),
        (reply(500), OutcomeUnknown),
        (rpc_error(-32004), OutcomeUnknown),
    ],
)
def test_steer_responses(handler: Handler, error: type[Exception] | None) -> None:
    for call in ("steer", "clarify"):
        client, requests = backend(handler)
        work = (
            client.steer("run_1", "добавь b.txt")
            if call == "steer"
            else client.clarify("run_1", QUESTION, "синий")
        )
        if error is None:
            asyncio.run(closing(client, work))
        else:
            with pytest.raises(error):
                asyncio.run(closing(client, work))
        if call == "steer":
            message = sent(requests[0])["params"]["message"]
            assert message["taskId"] == "run_1"
            assert message["parts"] == [{"text": "добавь b.txt"}]


def frame(body: dict[str, Any]) -> str:
    return f"data: {json.dumps(body)}\n\n"


STEP = {"seq": 1, "event": "tool.started", "tool": "terminal", "preview": "ls"}
STREAM = (
    frame({"jsonrpc": "2.0", "id": "1", "result": {"task": task("TASK_STATE_WORKING")}})
    + ": keepalive\n\n"
    + frame(
        {
            "jsonrpc": "2.0",
            "id": "1",
            "result": {
                "statusUpdate": {
                    "taskId": "r",
                    "status": {"state": "TASK_STATE_WORKING"},
                    "metadata": {EXT: STEP},
                }
            },
        }
    )
    + frame(
        {
            "jsonrpc": "2.0",
            "id": "1",
            "result": {
                "statusUpdate": {
                    "taskId": "r",
                    "status": {"state": "TASK_STATE_COMPLETED"},
                }
            },
        }
    )
)


def stream(text: str) -> Handler:
    return lambda _: httpx.Response(
        200, text=text, headers={"Content-Type": "text/event-stream"}
    )


async def collect(
    client: A2ABackend, run_id: str, last_seq: int | None
) -> list[dict[str, Any]]:
    try:
        return [event async for event in client.events(run_id, last_seq)]
    finally:
        await client.aclose()


def test_events_frames() -> None:
    client, requests = backend(stream(STREAM))
    events = asyncio.run(collect(client, "run_1", None))
    assert events == [STEP]
    body = sent(requests[0])
    assert body["method"] == "SubscribeToTask"
    assert body["params"] == {"id": "run_1"}
    assert requests[0].headers["Accept"] == "text/event-stream"
    assert requests[0].extensions["timeout"]["read"] == 30.0
    client, requests = backend(stream(STREAM))
    asyncio.run(collect(client, "run_1", 4))
    assert sent(requests[0])["params"] == {
        "id": "run_1",
        "metadata": {EXT: {"lastSeq": 4}},
    }


def test_events_not_found() -> None:
    client, _ = backend(rpc_error(-32001))
    with pytest.raises(RunNotFound):
        asyncio.run(collect(client, "run_1", None))
    client, _ = backend(rpc_error(-32004))
    with pytest.raises(OutcomeUnknown):
        asyncio.run(collect(client, "run_1", None))
    error = frame({"jsonrpc": "2.0", "id": "1", "error": {"code": -32001}})
    client, _ = backend(stream(error))
    with pytest.raises(RunNotFound):
        asyncio.run(collect(client, "run_1", None))
    error = frame({"jsonrpc": "2.0", "id": "1", "error": {"code": -32603}})
    client, _ = backend(stream(error))
    with pytest.raises(OutcomeUnknown):
        asyncio.run(collect(client, "run_1", None))


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectError])
def test_events_transport_error(error: type[httpx.TransportError]) -> None:
    client, _ = backend(fail(error))
    with pytest.raises(OutcomeUnknown):
        asyncio.run(collect(client, "run_1", None))


CARD = {
    "name": "Hermes (voca)",
    "description": "Hermes agent.",
    "supportedInterfaces": [
        {"url": "https://other.example/grpc", "protocolBinding": "GRPC"},
        {"url": "https://card.example/a2a", "protocolBinding": "JSONRPC"},
    ],
    "skills": [{"id": "a", "name": "Код"}, {"id": "b", "name": "Логи"}],
}


def agent(name: str, card: str, url: str = "", token: str = "KEY") -> DelegationAgent:
    return DelegationAgent(name=name, card_url=card, token_env=token, url=url)


def test_connect(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "broken.example":
            return httpx.Response(500)
        if request.url.host == "bare.example":
            return httpx.Response(200, json={**CARD, "skills": []})
        return httpx.Response(200, json=CARD)

    agents = [
        agent("hermes", "https://card.example/.well-known/agent-card.json"),
        agent("pinned", "https://card.example/c.json", url="https://pin.example/a2a"),
        agent("nokey", "https://card.example/c.json", token="EMPTY"),
        agent("broken", "https://broken.example/c.json"),
        agent("fallback", "https://broken.example/c.json", url="https://f.example/a2a"),
        agent("bare", "https://bare.example/c.json"),
    ]

    async def main() -> list[A2ABackend]:
        backends = await connect(
            agents,
            {"KEY": "k", "EMPTY": ""},
            transport=httpx.MockTransport(handler),
        )
        for item in backends:
            await item.aclose()
        return backends

    with caplog.at_level(logging.WARNING, logger="voca.tasks"):
        backends = asyncio.run(main())
    assert [(b.name, b.url, b.description) for b in backends] == [
        ("hermes", "https://card.example/a2a", "Hermes agent. Умения: Код; Логи."),
        ("pinned", "https://pin.example/a2a", "Hermes agent. Умения: Код; Логи."),
        ("fallback", "https://f.example/a2a", ""),
        ("bare", "https://card.example/a2a", "Hermes agent."),
    ]
    text = caplog.text
    assert "delegation agent off: nokey: EMPTY not set" in text
    assert "delegation agent off: broken: card https://broken.example/c.json" in text
    assert "k" not in [record.getMessage() for record in caplog.records]
