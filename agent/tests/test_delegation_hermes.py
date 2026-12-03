import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from voca.delegation.hermes import HermesBackend, map_run, question_of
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


def backend(
    handler: Handler, url: str = "https://h.example/"
) -> tuple[HermesBackend, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    return HermesBackend(url, "k", transport=httpx.MockTransport(record)), requests


def reply(status: int, body: Any = None) -> Handler:
    return lambda _: httpx.Response(status, json=body)


def fail(error: type[httpx.TransportError]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error("boom", request=request)

    return handler


def error_body(code: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": code}}


async def closing[T](client: HermesBackend, call: Any) -> T:
    try:
        result: T = await call
        return result
    finally:
        await client.aclose()


def test_create_run_request() -> None:
    client, requests = backend(
        reply(202, {"run_id": "run_1", "status": "started", "replayed": False})
    )
    run_id = asyncio.run(closing(client, client.create_run("key-1", "сделай")))
    assert run_id == "run_1"
    (request,) = requests
    assert request.method == "POST"
    assert request.url.path == "/v1/runs"
    assert str(request.url) == "https://h.example/v1/runs"
    assert request.headers["Authorization"] == "Bearer k"
    assert request.headers["Idempotency-Key"] == "key-1"
    assert request.headers["X-Hermes-Session-Key"] == "voca"
    assert json.loads(request.content) == {"input": "сделай", "session_id": "key-1"}


@pytest.mark.parametrize(
    "handler",
    [
        reply(400, error_body("invalid_request")),
        reply(409, error_body("idempotency_key_conflict")),
        reply(429, error_body("rate_limit_exceeded")),
        reply(503, error_body("gateway_draining")),
        fail(httpx.ConnectError),
    ],
)
def test_create_run_rejected(handler: Handler) -> None:
    client, _ = backend(handler)
    with pytest.raises(Rejected):
        asyncio.run(closing(client, client.create_run("k", "t")))


def test_create_run_rejected_reason() -> None:
    client, _ = backend(reply(429, error_body("rate_limit_exceeded")))
    with pytest.raises(Rejected) as caught:
        asyncio.run(closing(client, client.create_run("k", "t")))
    assert "rate_limit_exceeded" in caught.value.reason
    assert caught.value.reason.startswith("429")


@pytest.mark.parametrize(
    "handler",
    [
        reply(500),
        reply(502),
        reply(504),
        fail(httpx.ReadTimeout),
        fail(httpx.RemoteProtocolError),
        reply(202, {"status": "started"}),
    ],
)
def test_create_run_outcome_unknown(handler: Handler) -> None:
    client, _ = backend(handler)
    with pytest.raises(OutcomeUnknown):
        asyncio.run(closing(client, client.create_run("k", "t")))


APPROVAL = {
    "description": "d",
    "command": "rm -r x",
    "choices": ["once", "deny"],
    "request_id": "r1",
}
AUTHORITY_APPROVAL = {**APPROVAL, "request_id": "p1", "execution_generation": 3}
PENDING_CONTROLS = [
    {"kind": "clarify", "prompt_id": "c1", "execution_generation": 3},
    {
        "kind": "approval",
        "prompt_id": "p1",
        "execution_generation": 3,
        "command": "rm -r x",
        "description": "d",
        "choices": ["once", "deny"],
    },
]


@pytest.mark.parametrize(
    ("body", "stop_reason", "expected"),
    [
        ({"status": "started"}, None, RunState("r", TaskStatus.RUNNING)),
        ({"status": "queued"}, None, RunState("r", TaskStatus.RUNNING)),
        ({"status": "running"}, None, RunState("r", TaskStatus.RUNNING)),
        ({"status": "stopping"}, "timeout", RunState("r", TaskStatus.RUNNING)),
        (
            {"status": "waiting_for_approval", "approval": APPROVAL},
            None,
            RunState("r", TaskStatus.WAITING_APPROVAL, approval=APPROVAL),
        ),
        (
            {
                "status": "waiting_for_approval",
                "approval": None,
                "pending_controls": PENDING_CONTROLS,
                "execution_generation": 3,
            },
            None,
            RunState("r", TaskStatus.WAITING_APPROVAL, approval=AUTHORITY_APPROVAL),
        ),
        (
            {"status": "completed", "output": "готово"},
            None,
            RunState("r", TaskStatus.SUCCEEDED, result="готово"),
        ),
        (
            {"status": "failed", "error": "boom"},
            None,
            RunState("r", TaskStatus.FAILED, error="boom"),
        ),
        (
            {"status": "cancelled"},
            "user",
            RunState("r", TaskStatus.FAILED, error="cancelled"),
        ),
        (
            {"status": "cancelled"},
            "timeout",
            RunState("r", TaskStatus.FAILED, error="timeout"),
        ),
        (
            {"status": "cancelled"},
            None,
            RunState("r", TaskStatus.FAILED, error="interrupted by gateway restart"),
        ),
        (
            {"status": "interrupted", "error": "owner died"},
            None,
            RunState("r", TaskStatus.FAILED, error="owner died"),
        ),
        (
            {"status": "interrupted"},
            None,
            RunState("r", TaskStatus.FAILED, error="interrupted"),
        ),
        (
            {"status": "unknown", "admission_id": "a1", "execution_generation": 2},
            None,
            RunState(
                "r",
                TaskStatus.UNKNOWN,
                admission={"admission_id": "a1", "execution_generation": 2},
            ),
        ),
    ],
)
def test_map_run_all_statuses(
    body: dict[str, Any], stop_reason: str | None, expected: RunState
) -> None:
    assert map_run({"run_id": "r", **body}, stop_reason) == expected


def test_map_run_unknown_status() -> None:
    with pytest.raises(OutcomeUnknown):
        map_run({"run_id": "r", "status": "teleported"}, None)


def clarify_control(question: str, choices: list[str]) -> dict[str, Any]:
    return {
        "kind": "clarify",
        "prompt_id": "8a68602ace",
        "execution_generation": 1,
        "question": question,
        "choices": choices,
        "multi_select": False,
    }


def test_map_run_clarify_waiting_answer() -> None:
    body = {
        "run_id": "r",
        "status": "running",
        "pending_controls": [
            clarify_control(
                'Какой цвет выбрать: красный или синий?\nReply "skip" to skip '
                "this question.",
                ["красный (Recommended)", "синий"],
            )
        ],
    }
    state = map_run(body, None)
    assert state.status == TaskStatus.WAITING_ANSWER
    assert state.question == {
        "request_id": "8a68602ace",
        "execution_generation": 1,
        "question": "Какой цвет выбрать: красный или синий?",
        "choices": ["красный", "синий"],
        "multi_select": False,
    }


def test_question_of_keeps_plain_text() -> None:
    plain = question_of(
        {"pending_controls": [clarify_control("Какой цвет выбрать?", [])]}
    )
    assert plain is not None
    assert plain["question"] == "Какой цвет выбрать?"
    lines = question_of(
        {
            "pending_controls": [
                clarify_control(
                    "Какой цвет выбрать?\nКрасный или синий?",
                    ["красный (Recommended) или нет", "синий"],
                )
            ]
        }
    )
    assert lines is not None
    assert lines["question"] == "Какой цвет выбрать?\nКрасный или синий?"
    assert lines["choices"] == ["красный (Recommended) или нет", "синий"]


def test_map_run_approval_wins_over_clarify() -> None:
    body = {
        "run_id": "r",
        "status": "waiting_for_approval",
        "pending_controls": [
            {
                "kind": "approval",
                "description": "rm",
                "command": "rm -rf x",
                "choices": ["once", "deny"],
                "prompt_id": "a1",
                "execution_generation": 1,
            },
            clarify_control("Какой цвет выбрать?", ["красный", "синий"]),
        ],
    }
    state = map_run(body, None)
    assert state.status == TaskStatus.WAITING_APPROVAL
    assert state.question is None


def test_map_run_running_without_clarify() -> None:
    state = map_run({"run_id": "r", "status": "running", "pending_controls": []}, None)
    assert state == RunState("r", TaskStatus.RUNNING)


def test_get_run_not_found() -> None:
    client, requests = backend(reply(404, error_body("run_not_found")))
    with pytest.raises(RunNotFound):
        asyncio.run(closing(client, client.get_run("run_1", None)))
    assert requests[0].method == "GET"
    assert requests[0].url.path == "/v1/runs/run_1"
    client, _ = backend(reply(500))
    with pytest.raises(OutcomeUnknown):
        asyncio.run(closing(client, client.get_run("run_1", None)))
    client, _ = backend(reply(200, {"run_id": "run_1", "status": "running"}))
    state = asyncio.run(closing(client, client.get_run("run_1", None)))
    assert state == RunState("run_1", TaskStatus.RUNNING)


def test_stop_responses() -> None:
    client, requests = backend(reply(200, {"run_id": "run_1", "status": "stopping"}))
    assert asyncio.run(closing(client, client.stop("run_1", "timeout"))) is None
    assert requests[0].method == "POST"
    assert requests[0].url.path == "/v1/runs/run_1/stop"
    assert requests[0].content == b""
    client, _ = backend(
        reply(200, {"run_id": "run_1", "status": "completed", "output": "успел"})
    )
    assert asyncio.run(closing(client, client.stop("run_1", "timeout"))) == RunState(
        "run_1", TaskStatus.SUCCEEDED, result="успел"
    )
    client, _ = backend(reply(409, error_body("run_not_active")))
    assert asyncio.run(closing(client, client.stop("run_1", "timeout"))) is None
    client, _ = backend(reply(200, {"run_id": "run_1", "status": "cancelled"}))
    assert asyncio.run(closing(client, client.stop("run_1", "timeout"))) == RunState(
        "run_1", TaskStatus.FAILED, error="timeout"
    )


def test_approve_requests() -> None:
    client, requests = backend(reply(200, {"ok": True}))

    async def main() -> None:
        await client.approve("run_1", "once", APPROVAL)
        await client.approve("run_1", "deny", {"description": "d"})
        await client.approve("run_1", "once", AUTHORITY_APPROVAL)
        await client.aclose()

    asyncio.run(main())
    assert [request.url.path for request in requests] == [
        "/v1/runs/run_1/approval",
        "/v1/runs/run_1/approval",
        "/v1/runs/run_1/approval",
    ]
    assert json.loads(requests[0].content) == {"choice": "once", "request_id": "r1"}
    assert json.loads(requests[1].content) == {"choice": "deny"}
    assert json.loads(requests[2].content) == {
        "request_id": "p1",
        "execution_generation": 3,
        "choice": "once",
    }
    client, _ = backend(reply(409, error_body("approval_not_pending")))
    with pytest.raises(ApprovalNotActive):
        asyncio.run(closing(client, client.approve("run_1", "once", APPROVAL)))


def test_approve_authority_resolved() -> None:
    client, requests = backend(
        reply(200, {"run_id": "run_1", "status": "resolved", "prompt_id": "p1"})
    )
    asyncio.run(closing(client, client.approve("run_1", "deny", AUTHORITY_APPROVAL)))
    assert json.loads(requests[0].content) == {
        "request_id": "p1",
        "execution_generation": 3,
        "choice": "deny",
    }


def test_resolve_unknown_body() -> None:
    admission = {"admission_id": "a1", "execution_generation": 2}
    client, requests = backend(reply(200, {"outcome": "interrupted"}))
    asyncio.run(closing(client, client.resolve_unknown("run_1", admission)))
    assert requests[0].url.path == "/v1/runs/run_1/resolve-unknown"
    assert json.loads(requests[0].content) == admission


def test_steer_request() -> None:
    client, requests = backend(reply(200, {"run_id": "run_1", "status": "running"}))
    asyncio.run(closing(client, client.steer("run_1", "добавь b.txt")))
    assert requests[0].method == "POST"
    assert requests[0].url.path == "/v1/runs/run_1/steer"
    assert json.loads(requests[0].content) == {"input": "добавь b.txt"}


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (409, "run_not_accepting_steer", NotSteerable),
        (409, "steer_not_accepted", NotSteerable),
        (400, "invalid_steer_input", Rejected),
        (404, "run_not_found", RunNotFound),
        (500, "internal", OutcomeUnknown),
    ],
)
def test_steer_responses(status: int, code: str, error: type[Exception]) -> None:
    client, _ = backend(reply(status, error_body(code)))
    with pytest.raises(error):
        asyncio.run(closing(client, client.steer("run_1", "добавь b.txt")))


QUESTION = {
    "request_id": "p1",
    "execution_generation": 1,
    "question": "Какой цвет выбрать?",
    "choices": ["красный", "синий"],
    "multi_select": False,
    "asked_at": 5.0,
}


def test_clarify_request() -> None:
    client, requests = backend(reply(200, {"status": "resolved"}))
    asyncio.run(closing(client, client.clarify("run_1", QUESTION, "синий")))
    assert requests[0].method == "POST"
    assert requests[0].url.path == "/v1/runs/run_1/clarify"
    assert json.loads(requests[0].content) == {
        "request_id": "p1",
        "execution_generation": 1,
        "answer": "синий",
    }


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (200, {"status": "resolved"}, None),
        (200, {"status": "already_resolved"}, NotSteerable),
        (409, error_body("clarify_not_active"), NotSteerable),
        (404, error_body("run_not_found"), RunNotFound),
        (400, error_body("invalid_clarify"), Rejected),
        (500, error_body("internal"), OutcomeUnknown),
    ],
)
def test_clarify_responses(
    status: int, body: dict[str, Any], error: type[Exception] | None
) -> None:
    client, _ = backend(reply(status, body))
    call = closing(client, client.clarify("run_1", QUESTION, "синий"))
    if error is None:
        asyncio.run(call)
        return
    with pytest.raises(error):
        asyncio.run(call)


STREAM = (
    ": open\n\n"
    'id: 0\ndata: {"event": "tool.started", "seq": 0, "tool": "terminal"}\n\n'
    ": keepalive\n\n"
    'id: 1\ndata: {"event": "message.delta", "seq": 1, "delta": "x"}\n\n'
    ": stream closed\n\n"
)


async def collect(
    client: HermesBackend, run_id: str, last_seq: int | None
) -> list[dict[str, Any]]:
    try:
        return [event async for event in client.events(run_id, last_seq)]
    finally:
        await client.aclose()


def test_events_request_and_frames() -> None:
    client, requests = backend(lambda _: httpx.Response(200, text=STREAM))
    events = asyncio.run(collect(client, "run_1", 4))
    assert requests[0].method == "GET"
    assert requests[0].url.path == "/v1/runs/run_1/events"
    assert dict(requests[0].url.params) == {"last_seq": "4"}
    assert requests[0].headers["Authorization"] == "Bearer k"
    assert requests[0].extensions["timeout"]["read"] == 30.0
    assert [event["seq"] for event in events] == [0, 1]
    client, requests = backend(lambda _: httpx.Response(200, text=STREAM))
    asyncio.run(collect(client, "run_1", None))
    assert dict(requests[0].url.params) == {}


def test_events_not_found() -> None:
    client, _ = backend(reply(404, error_body("run_not_found")))
    with pytest.raises(RunNotFound):
        asyncio.run(collect(client, "run_1", None))


def test_events_server_error() -> None:
    client, _ = backend(reply(500, error_body("internal")))
    with pytest.raises(OutcomeUnknown):
        asyncio.run(collect(client, "run_1", None))


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectError])
def test_events_transport_error(error: type[httpx.TransportError]) -> None:
    client, _ = backend(fail(error))
    with pytest.raises(OutcomeUnknown):
        asyncio.run(collect(client, "run_1", None))
