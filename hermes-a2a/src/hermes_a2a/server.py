import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator, Awaitable
from contextlib import aclosing, suppress
from typing import Any

import httpx
from aiohttp import web

from hermes_a2a import VERSION
from hermes_a2a.card import card
from hermes_a2a.mapping import (
    EXT,
    TERMINAL,
    BadRun,
    approval_of,
    clarify_of,
    context_of,
    now,
    step_of,
    task_of,
)
from hermes_a2a.runs import Runs, Unreachable, Upstream

log = logging.getLogger("hermes_a2a")

POLL_S = 1.0
KEEPALIVE_S = 10.0
KEEPALIVE = b": keepalive\n\n"
BLOCK_S = 60.0
STEERABLE = frozenset({"started", "running", "queued"})
ASKING = frozenset({"started", "running", "stopping"})
FINAL_STATES = frozenset(
    {"TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED"}
)
METHODS = {
    "SendMessage": "send",
    "message/send": "send",
    "SendStreamingMessage": "stream",
    "message/stream": "stream",
    "GetTask": "get",
    "tasks/get": "get",
    "CancelTask": "cancel",
    "tasks/cancel": "cancel",
    "SubscribeToTask": "subscribe",
    "tasks/resubscribe": "subscribe",
}
UNSUPPORTED = frozenset(
    {
        "ListTasks",
        "tasks/list",
        "GetExtendedAgentCard",
        "agent/getAuthenticatedExtendedCard",
        "CreateTaskPushNotificationConfig",
        "GetTaskPushNotificationConfig",
        "ListTaskPushNotificationConfigs",
        "DeleteTaskPushNotificationConfig",
        "tasks/pushNotificationConfig/set",
        "tasks/pushNotificationConfig/get",
        "tasks/pushNotificationConfig/list",
        "tasks/pushNotificationConfig/delete",
    }
)
RUNS = web.AppKey("runs", Runs)
PUBLIC_URL = web.AppKey("public_url", str)


class Fault(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def error(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            error["data"] = self.data
        return error


class Unauthorized(Exception):
    pass


CONFLICTS = {
    "stop": (-32002, "task not cancelable"),
    "approval": (-32100, "approval not pending"),
    "clarify": (-32101, "not steerable"),
    "steer": (-32101, "not steerable"),
}


def fault(error: Upstream | Unreachable, action: str) -> Exception:
    if isinstance(error, Unreachable):
        return Fault(-32603, "upstream unreachable", {"error": error.name})
    data = {"status": error.status, "code": error.code}
    if error.status == 401:
        return Unauthorized()
    if error.status == 404:
        return Fault(-32001, "task not found", data)
    if error.status == 409 and action in CONFLICTS:
        code, message = CONFLICTS[action]
        return Fault(code, message, data)
    if 400 <= error.status < 500 or error.status == 503:
        return Fault(-32102, "upstream rejected", data)
    return Fault(-32603, "upstream error", data)


async def call[T](action: str, work: Awaitable[T]) -> T:
    try:
        return await work
    except (Upstream, Unreachable) as error:
        raise fault(error, action) from error


def bearer(request: web.Request) -> str | None:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def text_of(parts: list[Any]) -> str:
    return "\n".join(
        part["text"]
        for part in parts
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    )


def control_of(parts: list[Any]) -> dict[str, Any] | None:
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get("data"), dict):
            continue
        data: dict[str, Any] = part["data"]
        if data.get("kind") in ("approval", "clarify"):
            return data
    return None


def task_id_of(params: dict[str, Any]) -> str:
    task_id = params.get("id")
    if not isinstance(task_id, str) or not task_id:
        raise Fault(-32602, "params.id is required")
    return task_id


def state_of(task: dict[str, Any]) -> str:
    value: str = task["status"]["state"]
    return value


def unauthorized() -> web.Response:
    return web.json_response(
        {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "unauthorized"},
        },
        status=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


def frame(body: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(body, ensure_ascii=False)}\n\n".encode()


class Session:
    def __init__(self, runs: Runs, token: str) -> None:
        self.runs = runs
        self.token = token

    async def get(self, task_id: str) -> dict[str, Any]:
        body = await call("get", self.runs.get(self.token, task_id))
        if body.get("status") == "unknown":
            admission = {
                "admission_id": body.get("admission_id"),
                "execution_generation": body.get("execution_generation"),
            }
            try:
                await self.runs.resolve_unknown(self.token, task_id, admission)
            except (Upstream, Unreachable):
                pass
        return task_of(body, context_of(body))

    async def send(self, params: dict[str, Any], immediate: bool) -> dict[str, Any]:
        message = params.get("message")
        if not isinstance(message, dict):
            raise Fault(-32602, "params.message is required")
        parts = message.get("parts")
        parts = parts if isinstance(parts, list) else []
        task_id = message.get("taskId")
        if isinstance(task_id, str) and task_id:
            return await self.reply(task_id, parts)
        text = text_of(parts)
        message_id = message.get("messageId")
        if not text or not isinstance(message_id, str) or not message_id:
            raise Fault(-32602, "message needs messageId and text")
        context = message.get("contextId")
        context_id = context if isinstance(context, str) and context else message_id
        body = await call(
            "create", self.runs.create(self.token, text, context_id, message_id)
        )
        run_id = body.get("run_id")
        if not isinstance(run_id, str):
            raise Fault(-32006, "upstream gave no run_id")
        configuration = params.get("configuration")
        if immediate or (
            isinstance(configuration, dict)
            and configuration.get("returnImmediately") is True
        ):
            status = {"state": "TASK_STATE_SUBMITTED", "timestamp": now()}
            return {"id": run_id, "contextId": context_id, "status": status}
        deadline = time.monotonic() + BLOCK_S
        while True:
            task = await self.get(run_id)
            state = state_of(task)
            if state == "TASK_STATE_INPUT_REQUIRED" or state in FINAL_STATES:
                return task
            if time.monotonic() >= deadline:
                return task
            await asyncio.sleep(POLL_S)

    async def reply(self, task_id: str, parts: list[Any]) -> dict[str, Any]:
        body = await call("get", self.runs.get(self.token, task_id))
        status = body.get("status")
        control = control_of(parts)
        text = text_of(parts)
        if control is not None and control.get("kind") == "approval":
            await self.approve(task_id, body, control)
        elif control is not None:
            clarify = clarify_of(body) if status in ASKING else None
            if clarify is None or clarify["request_id"] != control.get("request_id"):
                raise Fault(-32101, "no pending question with this request_id")
            await self.clarify(task_id, clarify, control.get("answer"))
        elif text:
            clarify = clarify_of(body) if status in ASKING else None
            if clarify is not None:
                await self.clarify(task_id, clarify, text)
            elif status in STEERABLE:
                await call("steer", self.runs.steer(self.token, task_id, text))
            elif status in TERMINAL:
                raise Fault(-32004, "task is terminal")
            else:
                raise Fault(-32101, "task does not take text now")
        else:
            raise Fault(-32602, "message needs text or a control part")
        return await self.get(task_id)

    async def approve(
        self, task_id: str, body: dict[str, Any], control: dict[str, Any]
    ) -> None:
        request_id = control.get("request_id")
        choice = control.get("choice")
        payload: dict[str, Any] | None = None
        for pending in body.get("pending_controls") or []:
            if (
                isinstance(pending, dict)
                and pending.get("kind") == "approval"
                and pending.get("prompt_id") == request_id
            ):
                payload = {
                    "request_id": request_id,
                    "execution_generation": pending.get("execution_generation"),
                    "choice": choice,
                }
                break
        if payload is None:
            legacy = approval_of({"approval": body.get("approval")})
            if legacy is not None and legacy.get("request_id") == request_id:
                payload = {"request_id": request_id, "choice": choice}
        if payload is None or body.get("status") != "waiting_for_approval":
            raise Fault(-32100, "no pending approval with this request_id")
        await call("approval", self.runs.approval(self.token, task_id, payload))

    async def clarify(self, task_id: str, clarify: dict[str, Any], answer: Any) -> None:
        payload = {
            "request_id": clarify["request_id"],
            "execution_generation": clarify["execution_generation"],
            "answer": answer,
        }
        result = await call("clarify", self.runs.clarify(self.token, task_id, payload))
        if result.get("status") == "already_resolved":
            raise Fault(-32101, "question already resolved")

    async def cancel(self, task_id: str) -> dict[str, Any]:
        body = await call("stop", self.runs.stop(self.token, task_id))
        body = {"run_id": task_id, **body}
        return task_of(body, context_of(body))

    async def opening(self, task_id: str) -> dict[str, Any]:
        body = await call("get", self.runs.get(self.token, task_id))
        if body.get("status") in TERMINAL:
            raise Fault(-32004, "task is terminal")
        return task_of(body, context_of(body))

    async def updates(
        self, task: dict[str, Any], last_seq: int | None
    ) -> AsyncGenerator[dict[str, Any]]:
        task_id = task["id"]
        context_id = task["contextId"]
        events = self.runs.events(self.token, task_id, last_seq)
        async with aclosing(call_stream(events)) as steps:
            async for event in steps:
                step = step_of(event)
                if step is None:
                    continue
                yield {
                    "statusUpdate": {
                        "taskId": task_id,
                        "contextId": context_id,
                        "status": {"state": "TASK_STATE_WORKING", "timestamp": now()},
                        "metadata": {EXT: step},
                    }
                }
        last = await self.get(task_id)
        yield {
            "statusUpdate": {
                "taskId": task_id,
                "contextId": context_id,
                "status": last["status"],
            }
        }


async def call_stream(
    events: AsyncGenerator[dict[str, Any]],
) -> AsyncGenerator[dict[str, Any]]:
    try:
        async with aclosing(events):
            async for event in events:
                yield event
    except (Upstream, Unreachable) as error:
        raise fault(error, "events") from error


def last_seq_of(params: dict[str, Any]) -> int | None:
    metadata = params.get("metadata")
    if not isinstance(metadata, dict) or not isinstance(metadata.get(EXT), dict):
        return None
    seq = metadata[EXT].get("lastSeq")
    if isinstance(seq, int) and not isinstance(seq, bool):
        return seq
    return None


def failure_of(error: Exception) -> Fault:
    if isinstance(error, Fault):
        return error
    if isinstance(error, BadRun):
        return Fault(-32006, str(error))
    return Fault(-32600, "unauthorized")


async def stream(
    request: web.Request,
    session: Session,
    rid: Any,
    task: dict[str, Any],
    last_seq: int | None,
) -> web.StreamResponse:
    response = web.StreamResponse(
        headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
    )
    await response.prepare(request)
    updates = session.updates(task, last_seq)
    pending: asyncio.Future[dict[str, Any]] | None = None
    failure: Fault | None = None
    try:
        await response.write(
            frame({"jsonrpc": "2.0", "id": rid, "result": {"task": task}})
        )
        while True:
            if pending is None:
                pending = asyncio.ensure_future(anext(updates))
            done, _ = await asyncio.wait({pending}, timeout=KEEPALIVE_S)
            if not done:
                await response.write(KEEPALIVE)
                continue
            finished, pending = pending, None
            try:
                update = finished.result()
            except StopAsyncIteration:
                break
            await response.write(frame({"jsonrpc": "2.0", "id": rid, "result": update}))
    except ConnectionResetError:
        log.info("%s stream closed by the client", task["id"])
        return response
    except (Unauthorized, Fault, BadRun) as error:
        failure = failure_of(error)
    finally:
        if pending is not None:
            pending.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await pending
        await updates.aclose()
    with suppress(ConnectionResetError):
        if failure is not None:
            await response.write(
                frame({"jsonrpc": "2.0", "id": rid, "error": failure.error()})
            )
        await response.write_eof()
    return response


async def dispatch(
    request: web.Request, session: Session, rid: Any, kind: str, params: dict[str, Any]
) -> tuple[dict[str, Any] | web.StreamResponse, str]:
    if kind == "send":
        task = await session.send(params, immediate=False)
        return {"task": task}, task["id"]
    if kind == "get":
        task = await session.get(task_id_of(params))
        return {"task": task}, task["id"]
    if kind == "cancel":
        task = await session.cancel(task_id_of(params))
        return task, task["id"]
    if kind == "stream":
        sent = await session.send(params, immediate=True)
        task = await session.opening(sent["id"])
        return await stream(request, session, rid, task, None), task["id"]
    task_id = task_id_of(params)
    task = await session.opening(task_id)
    return await stream(request, session, rid, task, last_seq_of(params)), task_id


async def a2a(request: web.Request) -> web.StreamResponse:
    token = bearer(request)
    if token is None:
        log.info("- - unauthorized")
        return unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return web.json_response(
            {
                "jsonrpc": "2.0",
                "id": None,
                "error": Fault(-32700, "parse error").error(),
            }
        )
    rid = body.get("id") if isinstance(body, dict) else None
    method = body.get("method") if isinstance(body, dict) else None
    task_id = "-"
    try:
        if not isinstance(body, dict) or not isinstance(method, str):
            raise Fault(-32600, "invalid request")
        version = request.headers.get("A2A-Version", "").strip()
        if version not in ("", "1.0"):
            raise Fault(-32009, "version not supported", {"supported": ["1.0"]})
        if method in UNSUPPORTED:
            raise Fault(-32004, "unsupported operation")
        kind = METHODS.get(method)
        if kind is None:
            raise Fault(-32601, "method not found")
        params = body.get("params")
        if not isinstance(params, dict):
            raise Fault(-32602, "params must be an object")
        session = Session(request.app[RUNS], token)
        result, task_id = await dispatch(request, session, rid, kind, params)
    except Unauthorized:
        log.info("%s %s unauthorized", method, task_id)
        return unauthorized()
    except BadRun as error:
        log.info("%s %s error -32006", method, task_id)
        return web.json_response(
            {"jsonrpc": "2.0", "id": rid, "error": Fault(-32006, str(error)).error()}
        )
    except Fault as error:
        log.info("%s %s error %s", method, task_id, error.code)
        return web.json_response({"jsonrpc": "2.0", "id": rid, "error": error.error()})
    log.info("%s %s ok", method, task_id)
    if isinstance(result, web.StreamResponse):
        return result
    return web.json_response({"jsonrpc": "2.0", "id": rid, "result": result})


async def agent_card(request: web.Request) -> web.Response:
    return web.json_response(card(request.app[PUBLIC_URL]))


async def health(request: web.Request) -> web.Response:
    upstream = "ok" if await request.app[RUNS].health() else "down"
    return web.json_response({"status": "ok", "version": VERSION, "upstream": upstream})


def create_app(
    upstream: str,
    public_url: str,
    session_key: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> web.Application:
    app = web.Application()
    app[RUNS] = Runs(upstream, session_key, transport=transport)
    app[PUBLIC_URL] = public_url

    async def close(app: web.Application) -> None:
        await app[RUNS].aclose()

    app.on_cleanup.append(close)
    app.router.add_get("/.well-known/agent-card.json", agent_card)
    app.router.add_get("/health", health)
    app.router.add_post("/a2a", a2a)
    return app
