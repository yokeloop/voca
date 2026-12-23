from collections.abc import AsyncGenerator
from typing import Any

import httpx

from hermes_a2a.sse import Frames

TIMEOUT = httpx.Timeout(10.0, connect=3.0)
STREAM_TIMEOUT = httpx.Timeout(10.0, connect=3.0, read=30.0)
HEALTH_TIMEOUT = httpx.Timeout(3.0)


class Upstream(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(f"{status} {code}")
        self.status = status
        self.code = code


class Unreachable(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def code_of(response: httpx.Response) -> str:
    try:
        code = response.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return ""
    return str(code)


def body_of(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


class Runs:
    def __init__(
        self,
        upstream: str,
        session_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.session_key = session_key
        self.client = httpx.AsyncClient(
            base_url=upstream.strip().rstrip("/"),
            timeout=TIMEOUT,
            transport=transport,
        )

    async def _send(
        self,
        token: str,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self.client.request(
                method,
                path,
                json=json,
                headers={"Authorization": f"Bearer {token}", **(headers or {})},
            )
        except httpx.TransportError as error:
            raise Unreachable(type(error).__name__) from error
        if not response.is_success:
            raise Upstream(response.status_code, code_of(response))
        return body_of(response)

    async def create(
        self, token: str, text: str, session_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        return await self._send(
            token,
            "POST",
            "/v1/runs",
            {"input": text, "session_id": session_id},
            {
                "Idempotency-Key": idempotency_key,
                "X-Hermes-Session-Key": self.session_key,
            },
        )

    async def get(self, token: str, run_id: str) -> dict[str, Any]:
        return await self._send(token, "GET", f"/v1/runs/{run_id}")

    async def stop(self, token: str, run_id: str) -> dict[str, Any]:
        return await self._send(token, "POST", f"/v1/runs/{run_id}/stop")

    async def approval(
        self, token: str, run_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._send(token, "POST", f"/v1/runs/{run_id}/approval", body)

    async def clarify(
        self, token: str, run_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._send(token, "POST", f"/v1/runs/{run_id}/clarify", body)

    async def steer(self, token: str, run_id: str, text: str) -> dict[str, Any]:
        return await self._send(
            token, "POST", f"/v1/runs/{run_id}/steer", {"input": text}
        )

    async def resolve_unknown(
        self, token: str, run_id: str, admission: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._send(
            token, "POST", f"/v1/runs/{run_id}/resolve-unknown", admission
        )

    async def events(
        self, token: str, run_id: str, last_seq: int | None
    ) -> AsyncGenerator[dict[str, Any]]:
        params = {} if last_seq is None else {"last_seq": last_seq}
        try:
            async with self.client.stream(
                "GET",
                f"/v1/runs/{run_id}/events",
                params=params,
                headers={"Authorization": f"Bearer {token}"},
                timeout=STREAM_TIMEOUT,
            ) as response:
                if not response.is_success:
                    await response.aread()
                    raise Upstream(response.status_code, code_of(response))
                frames = Frames()
                async for line in response.aiter_lines():
                    event = frames.feed(line)
                    if event is not None:
                        yield event
        except httpx.TransportError as error:
            raise Unreachable(type(error).__name__) from error

    async def health(self) -> bool:
        try:
            response = await self.client.get("/health", timeout=HEALTH_TIMEOUT)
        except httpx.TransportError:
            return False
        return response.is_success

    async def aclose(self) -> None:
        await self.client.aclose()
