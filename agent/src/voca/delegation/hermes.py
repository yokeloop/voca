from collections.abc import AsyncIterator
from typing import Any, Literal

import httpx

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

SESSION_KEY = "voca"
HERMES_TERMINAL = frozenset({"completed", "failed", "cancelled", "interrupted"})
TIMEOUT = httpx.Timeout(10.0, connect=3.0)
STREAM_TIMEOUT = httpx.Timeout(10.0, connect=3.0, read=30.0)
RUNNING = frozenset({"started", "queued", "running", "stopping"})
APPROVAL_FIELDS = ("description", "command", "choices", "request_id")
RECOMMENDED = " (Recommended)"
SKIP = '"skip"'


def approval_of(body: dict[str, Any]) -> dict[str, Any] | None:
    for control in body.get("pending_controls") or []:
        if isinstance(control, dict) and control.get("kind") == "approval":
            return {
                "description": control.get("description"),
                "command": control.get("command"),
                "choices": control.get("choices"),
                "request_id": control.get("prompt_id"),
                "execution_generation": control.get("execution_generation"),
            }
    approval = body.get("approval")
    if not isinstance(approval, dict):
        return None
    return {key: approval[key] for key in APPROVAL_FIELDS if key in approval}


def question_of(body: dict[str, Any]) -> dict[str, Any] | None:
    for control in body.get("pending_controls") or []:
        if isinstance(control, dict) and control.get("kind") == "clarify":
            text = str(control.get("question") or "")
            head, cut, tail = text.rpartition("\n")
            if cut and SKIP in tail:
                text = head
            return {
                "request_id": control.get("prompt_id"),
                "execution_generation": control.get("execution_generation"),
                "question": text.strip(),
                "choices": [
                    str(choice).strip().removesuffix(RECOMMENDED)
                    for choice in control.get("choices") or []
                ],
                "multi_select": bool(control.get("multi_select")),
            }
    return None


def map_run(body: dict[str, Any], stop_reason: str | None) -> RunState:
    run_id = str(body.get("run_id", ""))
    status = body.get("status")
    if status in RUNNING:
        question = question_of(body)
        if question is not None:
            return RunState(run_id, TaskStatus.WAITING_ANSWER, question=question)
        return RunState(run_id, TaskStatus.RUNNING)
    if status == "waiting_for_approval":
        return RunState(run_id, TaskStatus.WAITING_APPROVAL, approval=approval_of(body))
    if status == "completed":
        return RunState(run_id, TaskStatus.SUCCEEDED, result=body.get("output") or "")
    if status in ("failed", "interrupted"):
        error = str(body["error"]) if body.get("error") else status
        return RunState(run_id, TaskStatus.FAILED, error=error)
    if status == "cancelled":
        if stop_reason == STOP_USER:
            return RunState(run_id, TaskStatus.FAILED, error=CANCELLED)
        if stop_reason == STOP_TIMEOUT:
            return RunState(run_id, TaskStatus.FAILED, error=model.TIMEOUT)
        return RunState(run_id, TaskStatus.FAILED, error=GATEWAY_RESTART)
    if status == "unknown":
        admission = {
            "admission_id": body.get("admission_id"),
            "execution_generation": body.get("execution_generation"),
        }
        return RunState(run_id, TaskStatus.UNKNOWN, admission=admission)
    raise OutcomeUnknown(f"статус {status!r}")


def error_code(response: httpx.Response) -> str:
    try:
        code = response.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return str(response.status_code)
    return f"{response.status_code} {code}"


def body_of(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError as error:
        raise OutcomeUnknown(f"{response.status_code}: тело не JSON") from error
    if not isinstance(body, dict):
        raise OutcomeUnknown(f"{response.status_code}: тело не объект")
    return body


class HermesBackend:
    def __init__(
        self,
        url: str,
        key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.client = httpx.AsyncClient(
            base_url=url.strip().rstrip("/"),
            headers={"Authorization": f"Bearer {key}"},
            timeout=TIMEOUT,
            transport=transport,
        )

    async def _send(
        self, method: str, path: str, json: dict[str, Any] | None = None
    ) -> httpx.Response:
        try:
            return await self.client.request(method, path, json=json)
        except httpx.TransportError as error:
            raise OutcomeUnknown(type(error).__name__) from error

    async def create_run(self, key: str, text: str) -> str:
        try:
            response = await self.client.post(
                "/v1/runs",
                json={"input": text, "session_id": key},
                headers={"Idempotency-Key": key, "X-Hermes-Session-Key": SESSION_KEY},
            )
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            raise Rejected("connect") from error
        except httpx.TransportError as error:
            raise OutcomeUnknown(type(error).__name__) from error
        if response.is_success:
            run_id = body_of(response).get("run_id")
            if not isinstance(run_id, str):
                raise OutcomeUnknown(f"{response.status_code}: нет run_id")
            return run_id
        if response.is_client_error or response.status_code == 503:
            raise Rejected(error_code(response))
        raise OutcomeUnknown(error_code(response))

    async def get_run(self, run_id: str, stop_reason: str | None) -> RunState:
        response = await self._send("GET", f"/v1/runs/{run_id}")
        if response.status_code == 200:
            return map_run(body_of(response), stop_reason)
        if response.status_code == 404:
            raise RunNotFound(error_code(response))
        raise OutcomeUnknown(error_code(response))

    async def stop(self, run_id: str, reason: str) -> RunState | None:
        response = await self._send("POST", f"/v1/runs/{run_id}/stop")
        if response.status_code == 200:
            body = body_of(response)
            if body.get("status") in HERMES_TERMINAL:
                return map_run(body, reason)
            return None
        if response.status_code == 409:
            return None
        if response.status_code == 404:
            raise RunNotFound(error_code(response))
        raise OutcomeUnknown(error_code(response))

    async def approve(
        self, run_id: str, choice: Literal["once", "deny"], approval: dict[str, Any]
    ) -> None:
        body: dict[str, Any] = {"choice": choice}
        if "execution_generation" in approval:
            body = {
                "request_id": approval.get("request_id"),
                "execution_generation": approval["execution_generation"],
                "choice": choice,
            }
        elif approval.get("request_id") is not None:
            body["request_id"] = approval["request_id"]
        response = await self._send("POST", f"/v1/runs/{run_id}/approval", body)
        if response.status_code == 200:
            return
        if response.status_code == 409:
            raise ApprovalNotActive(error_code(response))
        if response.is_client_error:
            raise Rejected(error_code(response))
        raise OutcomeUnknown(error_code(response))

    async def resolve_unknown(self, run_id: str, admission: dict[str, Any]) -> None:
        response = await self._send(
            "POST", f"/v1/runs/{run_id}/resolve-unknown", admission
        )
        if response.status_code != 200:
            raise OutcomeUnknown(error_code(response))

    async def steer(self, run_id: str, text: str) -> None:
        response = await self._send("POST", f"/v1/runs/{run_id}/steer", {"input": text})
        if response.status_code == 200:
            return
        if response.status_code == 409:
            raise NotSteerable(error_code(response))
        if response.status_code == 404:
            raise RunNotFound(error_code(response))
        if response.is_client_error:
            raise Rejected(error_code(response))
        raise OutcomeUnknown(error_code(response))

    async def clarify(self, run_id: str, question: dict[str, Any], answer: str) -> None:
        body = {
            "request_id": question.get("request_id"),
            "execution_generation": question.get("execution_generation"),
            "answer": answer,
        }
        response = await self._send("POST", f"/v1/runs/{run_id}/clarify", body)
        if response.status_code == 200:
            if body_of(response).get("status") == "already_resolved":
                raise NotSteerable("already_resolved")
            return
        if response.status_code == 409:
            raise NotSteerable(error_code(response))
        if response.status_code == 404:
            raise RunNotFound(error_code(response))
        if response.is_client_error:
            raise Rejected(error_code(response))
        raise OutcomeUnknown(error_code(response))

    async def events(
        self, run_id: str, last_seq: int | None
    ) -> AsyncIterator[dict[str, Any]]:
        params = {} if last_seq is None else {"last_seq": last_seq}
        try:
            async with self.client.stream(
                "GET",
                f"/v1/runs/{run_id}/events",
                params=params,
                timeout=STREAM_TIMEOUT,
            ) as response:
                if response.status_code == 404:
                    await response.aread()
                    raise RunNotFound(error_code(response))
                if response.status_code != 200:
                    await response.aread()
                    raise OutcomeUnknown(error_code(response))
                frames = Frames()
                async for line in response.aiter_lines():
                    event = frames.feed(line)
                    if event is not None:
                        yield event
        except httpx.TransportError as error:
            raise OutcomeUnknown(type(error).__name__) from error

    async def aclose(self) -> None:
        await self.client.aclose()
