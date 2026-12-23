import logging
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any, Literal

import httpx

from voca.config import DelegationAgent
from voca.delegation import model
from voca.delegation.model import (
    CANCELLED,
    GATEWAY_RESTART,
    STOP_TIMEOUT,
    STOP_USER,
    TaskStatus,
)
from voca.delegation.ports import (
    ApprovalNotActive,
    NotSteerable,
    OutcomeUnknown,
    Rejected,
    RunNotFound,
    RunState,
)
from voca.delegation.sse import Frames

log = logging.getLogger("voca.tasks")

EXT = "https://github.com/yokeloop/voca/blob/main/docs/a2a-control-v1.md"
TIMEOUT = httpx.Timeout(10.0, connect=3.0)
STREAM_TIMEOUT = httpx.Timeout(10.0, connect=3.0, read=30.0)
CARD_TIMEOUT = httpx.Timeout(5.0)
RECOMMENDED = " (Recommended)"
SKIP = '"skip"'
RUNNING = frozenset({"TASK_STATE_SUBMITTED", "TASK_STATE_WORKING"})
FINAL = frozenset(
    {
        "TASK_STATE_COMPLETED",
        "TASK_STATE_FAILED",
        "TASK_STATE_CANCELED",
        "TASK_STATE_REJECTED",
    }
)
NOT_FOUND = -32001
NOT_CANCELABLE = -32002
APPROVAL_NOT_PENDING = -32100
NOT_STEERABLE = -32101
UPSTREAM_REJECTED = -32102


class RpcHttp(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(str(status))
        self.status = status


class RpcError(Exception):
    def __init__(self, code: object, data: object) -> None:
        super().__init__(f"{code}")
        self.code = code
        self.data = data

    def reason(self) -> str:
        if isinstance(self.data, dict):
            return f"{self.data.get('status')} {self.data.get('code')}"
        return str(self.code)


def list_of(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def text_of(message: object) -> str:
    if not isinstance(message, dict):
        return ""
    return "\n".join(
        part["text"]
        for part in list_of(message.get("parts"))
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    )


def control_of(message: object) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return None
    for part in list_of(message.get("parts")):
        if isinstance(part, dict) and isinstance(part.get("data"), dict):
            data: dict[str, Any] = part["data"]
            if data.get("kind") in ("approval", "clarify"):
                return data
    metadata = message.get("metadata")
    if isinstance(metadata, dict) and isinstance(metadata.get(EXT), dict):
        data = metadata[EXT]
        if data.get("kind") in ("approval", "clarify"):
            return data
    return None


def question_of(data: dict[str, Any]) -> dict[str, Any]:
    text = str(data.get("question") or "")
    head, cut, tail = text.rpartition("\n")
    if cut and SKIP in tail:
        text = head
    return {
        "request_id": data.get("request_id"),
        "execution_generation": data.get("execution_generation"),
        "question": text.strip(),
        "choices": [
            str(choice).strip().removesuffix(RECOMMENDED)
            for choice in data.get("choices") or []
        ],
        "multi_select": bool(data.get("multi_select")),
    }


def map_task(task: dict[str, Any], stop_reason: str | None) -> RunState:
    run_id = str(task.get("id", ""))
    status = task.get("status")
    status = status if isinstance(status, dict) else {}
    state = status.get("state")
    message = status.get("message")
    if state in RUNNING:
        return RunState(run_id, TaskStatus.RUNNING)
    if state == "TASK_STATE_INPUT_REQUIRED":
        data = control_of(message)
        if data is not None and data.get("kind") == "approval":
            approval = {key: value for key, value in data.items() if key != "kind"}
            return RunState(run_id, TaskStatus.WAITING_APPROVAL, approval=approval)
        if data is not None:
            question = question_of(data)
            return RunState(run_id, TaskStatus.WAITING_ANSWER, question=question)
        message_id = message.get("messageId") if isinstance(message, dict) else None
        plain: dict[str, Any] = {
            "request_id": message_id or f"{run_id}:{status.get('timestamp')}",
            "question": text_of(message),
            "choices": [],
            "multi_select": False,
        }
        return RunState(run_id, TaskStatus.WAITING_ANSWER, question=plain)
    if state == "TASK_STATE_COMPLETED":
        texts = [
            text
            for artifact in list_of(task.get("artifacts"))
            if (text := text_of(artifact))
        ]
        result = "\n".join(texts) if texts else text_of(message)
        return RunState(run_id, TaskStatus.SUCCEEDED, result=result)
    if state == "TASK_STATE_FAILED":
        return RunState(run_id, TaskStatus.FAILED, error=text_of(message) or "failed")
    if state == "TASK_STATE_REJECTED":
        error = text_of(message) or "rejected"
        return RunState(run_id, TaskStatus.FAILED, error=error)
    if state == "TASK_STATE_AUTH_REQUIRED":
        return RunState(run_id, TaskStatus.FAILED, error="auth required")
    if state == "TASK_STATE_CANCELED":
        if stop_reason == STOP_USER:
            return RunState(run_id, TaskStatus.FAILED, error=CANCELLED)
        if stop_reason == STOP_TIMEOUT:
            return RunState(run_id, TaskStatus.FAILED, error=model.TIMEOUT)
        return RunState(run_id, TaskStatus.FAILED, error=GATEWAY_RESTART)
    raise OutcomeUnknown(f"состояние {state!r}")


def task_of(result: dict[str, Any]) -> dict[str, Any]:
    task = result.get("task")
    if not isinstance(task, dict):
        raise OutcomeUnknown("нет task")
    return task


def reply_of(run_id: str, part: dict[str, Any]) -> dict[str, Any]:
    message: dict[str, Any] = {
        "messageId": uuid.uuid4().hex,
        "taskId": run_id,
        "role": "ROLE_USER",
        "parts": [part],
    }
    if "data" in part:
        message["extensions"] = [EXT]
    return {"message": message}


class A2ABackend:
    def __init__(
        self,
        name: str,
        url: str,
        token: str,
        *,
        description: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = name
        self.url = url
        self.description = description
        self.client = httpx.AsyncClient(
            headers={
                "Authorization": f"Bearer {token}",
                "A2A-Version": "1.0",
                "A2A-Extensions": EXT,
            },
            timeout=TIMEOUT,
            transport=transport,
        )

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex,
            "method": method,
            "params": params,
        }

    async def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self.client.post(
                self.url, json=self._request(method, params)
            )
        except httpx.TransportError as error:
            raise OutcomeUnknown(type(error).__name__) from error
        if response.status_code != 200:
            raise RpcHttp(response.status_code)
        try:
            body = response.json()
        except ValueError as error:
            raise OutcomeUnknown("тело не JSON") from error
        return result_of(body)

    async def create_run(self, key: str, text: str) -> str:
        params = {
            "message": {
                "messageId": key,
                "contextId": key,
                "role": "ROLE_USER",
                "parts": [{"text": text}],
            },
            "configuration": {"returnImmediately": True},
        }
        try:
            result = await self._call("SendMessage", params)
        except OutcomeUnknown as error:
            if isinstance(error.__cause__, (httpx.ConnectError, httpx.ConnectTimeout)):
                raise Rejected("connect") from error
            raise
        except RpcHttp as error:
            if 400 <= error.status < 500 or error.status == 503:
                raise Rejected(str(error.status)) from error
            raise OutcomeUnknown(str(error.status)) from error
        except RpcError as error:
            if error.code == UPSTREAM_REJECTED:
                raise Rejected(error.reason()) from error
            raise OutcomeUnknown(str(error.code)) from error
        run_id = task_of(result).get("id")
        if not isinstance(run_id, str) or not run_id:
            raise OutcomeUnknown("нет task.id")
        return run_id

    async def get_run(self, run_id: str, stop_reason: str | None) -> RunState:
        try:
            result = await self._call("GetTask", {"id": run_id})
        except RpcError as error:
            if error.code == NOT_FOUND:
                raise RunNotFound(run_id) from error
            raise OutcomeUnknown(str(error.code)) from error
        except RpcHttp as error:
            raise OutcomeUnknown(str(error.status)) from error
        return map_task(task_of(result), stop_reason)

    async def stop(self, run_id: str, reason: str) -> RunState | None:
        try:
            result = await self._call("CancelTask", {"id": run_id})
        except RpcError as error:
            if error.code == NOT_CANCELABLE:
                return None
            if error.code == NOT_FOUND:
                raise RunNotFound(run_id) from error
            raise OutcomeUnknown(str(error.code)) from error
        except RpcHttp as error:
            raise OutcomeUnknown(str(error.status)) from error
        status = result.get("status")
        if isinstance(status, dict) and status.get("state") in FINAL:
            return map_task(result, reason)
        return None

    async def _reply(self, run_id: str, part: dict[str, Any]) -> None:
        try:
            await self._call("SendMessage", reply_of(run_id, part))
        except RpcError as error:
            if error.code == NOT_STEERABLE:
                raise NotSteerable(run_id) from error
            if error.code == NOT_FOUND:
                raise RunNotFound(run_id) from error
            if error.code == UPSTREAM_REJECTED:
                raise Rejected(error.reason()) from error
            raise OutcomeUnknown(str(error.code)) from error
        except RpcHttp as error:
            if 400 <= error.status < 500:
                raise Rejected(str(error.status)) from error
            raise OutcomeUnknown(str(error.status)) from error

    async def approve(
        self, run_id: str, choice: Literal["once", "deny"], approval: dict[str, Any]
    ) -> None:
        data = {
            "kind": "approval",
            "request_id": approval.get("request_id"),
            "choice": choice,
        }
        try:
            await self._call("SendMessage", reply_of(run_id, {"data": data}))
        except RpcError as error:
            if error.code == APPROVAL_NOT_PENDING:
                raise ApprovalNotActive(run_id) from error
            if error.code == UPSTREAM_REJECTED:
                raise Rejected(error.reason()) from error
            raise OutcomeUnknown(str(error.code)) from error
        except RpcHttp as error:
            if 400 <= error.status < 500:
                raise Rejected(str(error.status)) from error
            raise OutcomeUnknown(str(error.status)) from error

    async def resolve_unknown(self, run_id: str, admission: dict[str, Any]) -> None:
        return None

    async def steer(self, run_id: str, text: str) -> None:
        await self._reply(run_id, {"text": text})

    async def clarify(self, run_id: str, question: dict[str, Any], answer: str) -> None:
        if "execution_generation" not in question:
            await self._reply(run_id, {"text": answer})
            return
        data = {
            "kind": "clarify",
            "request_id": question.get("request_id"),
            "answer": answer,
        }
        await self._reply(run_id, {"data": data})

    async def events(
        self, run_id: str, last_seq: int | None
    ) -> AsyncIterator[dict[str, Any]]:
        params: dict[str, Any] = {"id": run_id}
        if last_seq is not None:
            params["metadata"] = {EXT: {"lastSeq": last_seq}}
        try:
            async with self.client.stream(
                "POST",
                self.url,
                json=self._request("SubscribeToTask", params),
                headers={"Accept": "text/event-stream"},
                timeout=STREAM_TIMEOUT,
            ) as response:
                if response.status_code != 200:
                    await response.aread()
                    raise OutcomeUnknown(str(response.status_code))
                content_type = response.headers.get("Content-Type", "")
                if content_type.startswith("application/json"):
                    await response.aread()
                    try:
                        body = response.json()
                    except ValueError as error:
                        raise OutcomeUnknown("тело не JSON") from error
                    raise frame_error(body, run_id)
                frames = Frames()
                async for line in response.aiter_lines():
                    frame = frames.feed(line)
                    if frame is None:
                        continue
                    if "error" in frame:
                        raise frame_error(frame, run_id)
                    step = step_of(frame)
                    if step is not None:
                        yield step
        except httpx.TransportError as error:
            raise OutcomeUnknown(type(error).__name__) from error

    async def aclose(self) -> None:
        await self.client.aclose()


def result_of(body: object) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise OutcomeUnknown("тело не объект")
    error = body.get("error")
    if isinstance(error, dict):
        raise RpcError(error.get("code"), error.get("data"))
    result = body.get("result")
    if not isinstance(result, dict):
        raise OutcomeUnknown("нет result")
    return result


def frame_error(body: object, run_id: str) -> Exception:
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    if code == NOT_FOUND:
        return RunNotFound(run_id)
    return OutcomeUnknown(f"ошибка {code!r}")


def step_of(frame: dict[str, Any]) -> dict[str, Any] | None:
    result = frame.get("result")
    update = result.get("statusUpdate") if isinstance(result, dict) else None
    metadata = update.get("metadata") if isinstance(update, dict) else None
    step = metadata.get(EXT) if isinstance(metadata, dict) else None
    return step if isinstance(step, dict) else None


def card_of(card: object) -> tuple[str, str]:
    if not isinstance(card, dict):
        raise TypeError("карточка не объект")
    url = ""
    for interface in card.get("supportedInterfaces") or []:
        if (
            isinstance(interface, dict)
            and interface.get("protocolBinding") == "JSONRPC"
        ):
            url = str(interface.get("url") or "")
            break
    description = str(card.get("description") or "")
    names = [
        str(skill["name"])
        for skill in card.get("skills") or []
        if isinstance(skill, dict) and skill.get("name")
    ]
    if names:
        description = f"{description} Умения: {'; '.join(names)}.".strip()
    return url, description


async def read_card(
    url: str, transport: httpx.AsyncBaseTransport | None
) -> tuple[str, str]:
    async with httpx.AsyncClient(timeout=CARD_TIMEOUT, transport=transport) as client:
        response = await client.get(url)
        response.raise_for_status()
        return card_of(response.json())


async def connect(
    agents: Sequence[DelegationAgent],
    env: Mapping[str, str],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[A2ABackend]:
    backends: list[A2ABackend] = []
    for agent in agents:
        token = env.get(agent.token_env, "")
        if not token:
            log.warning(
                "delegation agent off: %s: %s not set", agent.name, agent.token_env
            )
            continue
        try:
            card_url, description = await read_card(agent.card_url, transport)
        except (httpx.HTTPError, ValueError, TypeError) as error:
            if not agent.url:
                log.warning(
                    "delegation agent off: %s: card %s: %s",
                    agent.name,
                    agent.card_url,
                    error,
                )
                continue
            log.warning(
                "delegation agent without card: %s: card %s: %s",
                agent.name,
                agent.card_url,
                error,
            )
            card_url, description = "", ""
        url = agent.url or card_url
        if not url:
            log.warning(
                "delegation agent off: %s: card %s: no JSONRPC interface",
                agent.name,
                agent.card_url,
            )
            continue
        backends.append(
            A2ABackend(
                agent.name, url, token, description=description, transport=transport
            )
        )
    return backends
