import asyncio
import importlib.util
import json
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from aiohttp.test_utils import TestServer

from hermes_a2a import server
from hermes_a2a.mapping import EXT
from hermes_a2a.server import create_app


def load() -> ModuleType:
    path = Path(__file__).resolve().parent / "fake_runs.py"
    spec = importlib.util.spec_from_file_location("fake_runs", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fake_runs"] = module
    spec.loader.exec_module(module)
    return module


fake_runs = load()


@dataclass
class Bridge:
    client: httpx.AsyncClient
    log: list[dict[str, Any]]
    upstream: Any

    async def rpc(
        self,
        method: str,
        params: dict[str, Any],
        token: str | None = "k",
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        sent = {"A2A-Version": "1.0", **(headers or {})}
        if token is not None:
            sent["Authorization"] = f"Bearer {token}"
        return await self.client.post(
            "/a2a",
            json={"jsonrpc": "2.0", "id": 7, "method": method, "params": params},
            headers=sent,
        )

    async def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        response = await self.rpc(method, params)
        assert response.status_code == 200
        body: dict[str, Any] = response.json()
        assert body["id"] == 7
        return body

    async def send(self, text: str, message_id: str = "m1") -> dict[str, Any]:
        body = await self.call(
            "SendMessage",
            {
                "message": {
                    "messageId": message_id,
                    "role": "ROLE_USER",
                    "parts": [{"text": text}],
                },
                "configuration": {"returnImmediately": True},
            },
        )
        task: dict[str, Any] = body["result"]["task"]
        return task

    async def get(self, task_id: str) -> dict[str, Any]:
        body = await self.call("GetTask", {"id": task_id})
        task: dict[str, Any] = body["result"]
        assert "task" not in task
        return task

    async def answer(self, task_id: str, part: dict[str, Any]) -> dict[str, Any]:
        return await self.call(
            "SendMessage",
            {
                "message": {
                    "messageId": "m2",
                    "taskId": task_id,
                    "role": "ROLE_USER",
                    "parts": [part],
                }
            },
        )

    def sent(self, path: str) -> list[dict[str, Any]]:
        return [entry for entry in self.log if entry["path"] == path]

    def opened(self) -> list[str]:
        return self.upstream[fake_runs.OPEN]


def bridged(scenario: Callable[[Bridge], Awaitable[None]]) -> None:
    async def run() -> None:
        fake_app = fake_runs.make_app("k")
        fake = TestServer(fake_app)
        await fake.start_server()
        upstream = str(fake.make_url("")).rstrip("/")
        bridge = TestServer(create_app(upstream, "https://b.example/a2a", "voca"))
        await bridge.start_server()
        try:
            async with httpx.AsyncClient(
                base_url=str(bridge.make_url("")), timeout=10.0
            ) as client:
                await scenario(Bridge(client, fake_app[fake_runs.LOG], fake_app))
        finally:
            await bridge.close()
            await fake.close()

    asyncio.run(run())


def state(task: dict[str, Any]) -> str:
    value: str = task["status"]["state"]
    return value


def frames(text: str) -> list[dict[str, Any]]:
    return [
        json.loads(line.removeprefix("data:").strip())
        for line in text.splitlines()
        if line.startswith("data:")
    ]


def test_card_public() -> None:
    async def scenario(bridge: Bridge) -> None:
        card = await bridge.client.get("/.well-known/agent-card.json")
        assert card.status_code == 200
        assert card.json()["supportedInterfaces"][0]["url"] == "https://b.example/a2a"
        health = await bridge.client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["upstream"] == "ok"

    bridged(scenario)


def test_no_bearer_401() -> None:
    async def scenario(bridge: Bridge) -> None:
        response = await bridge.rpc("GetTask", {"id": "run_1"}, token=None)
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert response.json()["error"]["code"] == -32600

    bridged(scenario)


def test_wrong_bearer_401() -> None:
    async def scenario(bridge: Bridge) -> None:
        response = await bridge.rpc("GetTask", {"id": "run_1"}, token="bad")
        assert response.status_code == 401
        response = await bridge.rpc(
            "SendMessage",
            {"message": {"messageId": "m1", "parts": [{"text": "ok:x"}]}},
            token="bad",
        )
        assert response.status_code == 401

    bridged(scenario)


def test_bad_version() -> None:
    async def scenario(bridge: Bridge) -> None:
        response = await bridge.rpc(
            "GetTask", {"id": "run_1"}, headers={"A2A-Version": "0.3"}
        )
        assert response.json()["error"]["code"] == -32009

    bridged(scenario)


def test_unsupported_and_unknown_methods() -> None:
    async def scenario(bridge: Bridge) -> None:
        listed = await bridge.call("ListTasks", {})
        assert listed["error"]["code"] == -32004
        unknown = await bridge.call("Dance", {})
        assert unknown["error"]["code"] == -32601
        bad = await bridge.call("GetTask", {})
        assert bad["error"]["code"] == -32602

    bridged(scenario)


def test_send_message_idempotent() -> None:
    async def scenario(bridge: Bridge) -> None:
        first = await bridge.send("ok:a", "m1")
        second = await bridge.send("ok:a", "m1")
        assert first["id"] == second["id"]
        assert state(first) == "TASK_STATE_SUBMITTED"
        assert first["contextId"] == "m1"
        created = bridge.sent("/v1/runs")
        assert len(created) == 2
        for entry in created:
            assert entry["headers"]["Idempotency-Key"] == "m1"
            assert entry["headers"]["X-Hermes-Session-Key"] == "voca"
            assert entry["headers"]["Authorization"] == "Bearer k"
            assert entry["json"] == {"input": "ok:a", "session_id": "m1"}

    bridged(scenario)


def test_legacy_method_names() -> None:
    async def scenario(bridge: Bridge) -> None:
        sent = await bridge.call(
            "message/send",
            {
                "message": {"messageId": "m1", "parts": [{"text": "ok:a"}]},
                "configuration": {"returnImmediately": True},
            },
        )
        task_id = sent["result"]["task"]["id"]
        got = await bridge.call("tasks/get", {"id": task_id})
        assert got["result"]["id"] == task_id

    bridged(scenario)


def test_completed_artifact() -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("ok:x")
        assert state(await bridge.get(task["id"])) == "TASK_STATE_WORKING"
        done = await bridge.get(task["id"])
        assert state(done) == "TASK_STATE_COMPLETED"
        assert done["artifacts"] == [
            {"artifactId": "output", "parts": [{"text": "done: x"}]}
        ]

    bridged(scenario)


def approval_flow(choice: str, output: str) -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("approve:rm -r x")
        waiting = await bridge.get(task["id"])
        assert state(waiting) == "TASK_STATE_INPUT_REQUIRED"
        message = waiting["status"]["message"]
        data = message["parts"][1]["data"]
        assert data["kind"] == "approval"
        assert data["command"] == "rm -r x"
        assert message["metadata"][EXT] == data
        part = {"data": {"kind": "approval", "request_id": "p1", "choice": choice}}
        answered = await bridge.answer(task["id"], part)
        assert state(answered["result"]["task"]) == "TASK_STATE_COMPLETED"
        assert answered["result"]["task"]["artifacts"][0]["parts"] == [{"text": output}]
        (sent,) = bridge.sent(f"/v1/runs/{task['id']}/approval")
        assert sent["json"] == {
            "request_id": "p1",
            "execution_generation": 1,
            "choice": choice,
        }
        again = await bridge.answer(task["id"], part)
        assert again["error"]["code"] == -32100

    bridged(scenario)


def test_approval_once() -> None:
    approval_flow("once", "approved")


def test_approval_deny() -> None:
    approval_flow("deny", "denied")


def test_clarify_answer() -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("clarify:Какой?")
        waiting = await bridge.get(task["id"])
        assert state(waiting) == "TASK_STATE_INPUT_REQUIRED"
        data = waiting["status"]["message"]["metadata"][EXT]
        assert data["question"] == 'Какой?\nReply "skip" to skip'
        assert data["choices"] == ["A (Recommended)", "B"]
        part = {"data": {"kind": "clarify", "request_id": "q1", "answer": "B"}}
        answered = await bridge.answer(task["id"], part)
        assert state(answered["result"]["task"]) == "TASK_STATE_COMPLETED"
        assert answered["result"]["task"]["artifacts"][0]["parts"] == [
            {"text": "answer: B"}
        ]
        (sent,) = bridge.sent(f"/v1/runs/{task['id']}/clarify")
        assert sent["json"] == {
            "request_id": "q1",
            "execution_generation": 1,
            "answer": "B",
        }
        again = await bridge.answer(task["id"], part)
        assert again["error"]["code"] == -32101

    bridged(scenario)


def test_clarify_plain_text() -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("clarify:Какой?")
        answered = await bridge.answer(task["id"], {"text": "A"})
        assert answered["result"]["task"]["artifacts"][0]["parts"] == [
            {"text": "answer: A"}
        ]
        assert bridge.sent(f"/v1/runs/{task['id']}/steer") == []

    bridged(scenario)


def test_steer() -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("wait:")
        answered = await bridge.answer(task["id"], {"text": "слово"})
        assert answered["result"]["task"]["artifacts"][0]["parts"] == [
            {"text": "steered: слово"}
        ]
        (sent,) = bridge.sent(f"/v1/runs/{task['id']}/steer")
        assert sent["json"] == {"input": "слово"}
        late = await bridge.answer(task["id"], {"text": "ещё"})
        assert late["error"]["code"] == -32004

    bridged(scenario)


def test_cancel() -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("wait:")
        cancelled = await bridge.call("CancelTask", {"id": task["id"]})
        assert state(cancelled["result"]) == "TASK_STATE_CANCELED"
        stopped = await bridge.send("stopped:", "m2")
        refused = await bridge.call("CancelTask", {"id": stopped["id"]})
        assert refused["error"]["code"] == -32002

    bridged(scenario)


def test_unknown_resolved() -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("unknown:")
        assert state(await bridge.get(task["id"])) == "TASK_STATE_WORKING"
        (sent,) = bridge.sent(f"/v1/runs/{task['id']}/resolve-unknown")
        assert sent["json"] == {"admission_id": "a1", "execution_generation": 1}
        assert state(await bridge.get(task["id"])) == "TASK_STATE_WORKING"
        assert state(await bridge.get(task["id"])) == "TASK_STATE_COMPLETED"

    bridged(scenario)


def test_rejected() -> None:
    async def scenario(bridge: Bridge) -> None:
        body = await bridge.call(
            "SendMessage",
            {
                "message": {"messageId": "m1", "parts": [{"text": "reject:"}]},
                "configuration": {"returnImmediately": True},
            },
        )
        assert body["error"]["code"] == -32102
        assert body["error"]["data"] == {"status": 503, "code": "busy"}

    bridged(scenario)


def test_not_found() -> None:
    async def scenario(bridge: Bridge) -> None:
        body = await bridge.call("GetTask", {"id": "run_404"})
        assert body["error"]["code"] == -32001

    bridged(scenario)


async def subscribe(
    bridge: Bridge, task_id: str, metadata: dict[str, Any] | None = None
) -> httpx.Response:
    params: dict[str, Any] = {"id": task_id}
    if metadata is not None:
        params["metadata"] = metadata
    return await bridge.rpc("SubscribeToTask", params)


def test_subscribe_steps() -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("ok:x")
        response = await subscribe(bridge, task["id"])
        assert response.headers["Content-Type"].startswith("text/event-stream")
        first, *updates, last = frames(response.text)
        assert first["id"] == 7
        assert first["result"]["task"]["id"] == task["id"]
        assert [
            update["result"]["statusUpdate"]["metadata"][EXT]["seq"]
            for update in updates
        ] == [1, 2, 3]
        for update in updates:
            assert update["result"]["statusUpdate"]["taskId"] == task["id"]
            assert (
                update["result"]["statusUpdate"]["status"]["state"]
                == "TASK_STATE_WORKING"
            )
        assert updates[0]["result"]["statusUpdate"]["metadata"][EXT] == {
            "seq": 1,
            "event": "tool.started",
            "tool": "terminal",
            "preview": "ls",
        }
        final = last["result"]["statusUpdate"]
        assert "metadata" not in final
        assert final["status"]["state"] == "TASK_STATE_COMPLETED"

    bridged(scenario)


def test_subscribe_resume() -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("ok:x")
        response = await subscribe(bridge, task["id"], {EXT: {"lastSeq": 2}})
        _, *updates, _ = frames(response.text)
        assert [
            update["result"]["statusUpdate"]["metadata"][EXT]["seq"]
            for update in updates
        ] == [3]
        (events,) = bridge.sent(f"/v1/runs/{task['id']}/events")
        assert events["query"] == {"last_seq": "2"}

    bridged(scenario)


def test_subscribe_terminal() -> None:
    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("wait:")
        await bridge.call("CancelTask", {"id": task["id"]})
        response = await subscribe(bridge, task["id"])
        assert response.headers["Content-Type"].startswith("application/json")
        assert response.json()["error"]["code"] == -32004
        missing = await subscribe(bridge, "run_404")
        assert missing.json()["error"]["code"] == -32001

    bridged(scenario)


def test_streaming_message() -> None:
    async def scenario(bridge: Bridge) -> None:
        response = await bridge.rpc(
            "SendStreamingMessage",
            {"message": {"messageId": "m1", "parts": [{"text": "ok:x"}]}},
        )
        first, *updates, last = frames(response.text)
        assert first["result"]["task"]["id"] == "run_1"
        assert len(updates) == 3
        assert (
            last["result"]["statusUpdate"]["status"]["state"] == "TASK_STATE_COMPLETED"
        )

    bridged(scenario)


def test_blocking_send() -> None:
    async def scenario(bridge: Bridge) -> None:
        body = await bridge.call(
            "SendMessage",
            {"message": {"messageId": "m1", "parts": [{"text": "approve:rm -r x"}]}},
        )
        assert state(body["result"]["task"]) == "TASK_STATE_INPUT_REQUIRED"

    bridged(scenario)


def test_subscribe_keepalive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "KEEPALIVE_S", 0.05)

    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("wait:")
        lines: list[str] = []

        async def read() -> None:
            async with bridge.client.stream(
                "POST",
                "/a2a",
                json={
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "SubscribeToTask",
                    "params": {"id": task["id"]},
                },
                headers={"Authorization": "Bearer k"},
                timeout=httpx.Timeout(5.0, read=0.3),
            ) as response:
                async for line in response.aiter_lines():
                    lines.append(line)

        reader = asyncio.create_task(read())
        await asyncio.sleep(1.0)
        assert not reader.done()
        await bridge.call("CancelTask", {"id": task["id"]})
        await asyncio.wait_for(reader, 5)
        assert ": keepalive" in lines
        last = frames("\n".join(lines))[-1]
        assert (
            last["result"]["statusUpdate"]["status"]["state"] == "TASK_STATE_CANCELED"
        )

    bridged(scenario)


@pytest.mark.parametrize("keepalive", [0.05, 60.0])
def test_disconnect_closes_upstream(
    monkeypatch: pytest.MonkeyPatch, keepalive: float
) -> None:
    monkeypatch.setattr(server, "KEEPALIVE_S", keepalive)

    async def scenario(bridge: Bridge) -> None:
        task = await bridge.send("wait:")
        async with bridge.client.stream(
            "POST",
            "/a2a",
            json={
                "jsonrpc": "2.0",
                "id": 7,
                "method": "SubscribeToTask",
                "params": {"id": task["id"]},
            },
            headers={"Authorization": "Bearer k"},
        ) as response:
            assert response.status_code == 200
            for _ in range(100):
                if bridge.opened():
                    break
                await asyncio.sleep(0.02)
            assert bridge.opened() == [task["id"]]
        for _ in range(100):
            if not bridge.opened():
                break
            await asyncio.sleep(0.02)
        assert bridge.opened() == []

    bridged(scenario)
