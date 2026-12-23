import asyncio
import os
import select
import subprocess
import sys
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path

import pytest

from voca.delegation.a2a import A2ABackend
from voca.delegation.model import Task, TaskStatus
from voca.delegation.ports import Unavailable
from voca.delegation.service import DelegationService
from voca.delegation.sqlite import SqliteTaskRepository

BRIDGE = Path(__file__).resolve().parents[2] / "hermes-a2a"


def start(args: list[str], env: dict[str, str]) -> tuple[subprocess.Popen[str], str]:
    process = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env
    )
    assert process.stdout is not None
    ready, _, _ = select.select([process.stdout], [], [], 20)
    if not ready:
        process.kill()
        raise AssertionError(f"not started: {args}")
    line = process.stdout.readline().strip()
    assert line.startswith("listening "), line
    return process, line.removeprefix("listening ")


@pytest.fixture(scope="module")
def bridge() -> Iterator[str]:
    env = {**os.environ, "PYTHONPATH": str(BRIDGE / "src")}
    fake, upstream = start(
        [sys.executable, str(BRIDGE / "tests" / "fake_runs.py"), "--port", "0"], env
    )
    try:
        server, url = start(
            [
                sys.executable,
                "-m",
                "hermes_a2a",
                "--port",
                "0",
                "--upstream",
                upstream,
                "--public-url",
                "http://127.0.0.1/a2a",
            ],
            env,
        )
        try:
            yield f"{url}/a2a"
        finally:
            server.terminate()
            server.wait(10)
    finally:
        fake.terminate()
        fake.wait(10)


async def tick(_: float) -> None:
    await asyncio.sleep(0.05)


def service_of(
    tmp_path: Path, url: str, token: str = "k"
) -> tuple[DelegationService, SqliteTaskRepository, A2ABackend]:
    repo = SqliteTaskRepository.open(tmp_path / "tasks.sqlite3")
    backend = A2ABackend("hermes", url, token)
    service = DelegationService(repo, backend, run_timeout=60, sleep=tick)
    return service, repo, backend


async def until(repo: SqliteTaskRepository, key: str, status: TaskStatus) -> Task:
    for _ in range(200):
        task = await repo.get(key)
        if task is not None and task.status == status:
            return task
        await asyncio.sleep(0.05)
    raise AssertionError(f"{key} never {status}")


Scenario = Callable[[DelegationService, SqliteTaskRepository], Awaitable[None]]


def run(tmp_path: Path, url: str, scenario: Scenario) -> None:
    async def main() -> None:
        service, repo, backend = service_of(tmp_path, url)
        try:
            await scenario(service, repo)
        finally:
            await backend.aclose()
            repo.close()

    asyncio.run(main())


def test_e2e_success(tmp_path: Path, bridge: str) -> None:
    async def scenario(service: DelegationService, repo: SqliteTaskRepository) -> None:
        task = await service.delegate("e2e-ok", "ok:x")
        assert task.status == TaskStatus.RUNNING
        follower = asyncio.create_task(service.follow("e2e-ok"))
        for _ in range(200):
            if len(await repo.list_steps("e2e-ok")) == 3:
                break
            await asyncio.sleep(0.05)
        done = await service.watch("e2e-ok")
        await asyncio.wait_for(follower, 10)
        assert done.status == TaskStatus.SUCCEEDED
        assert done.result == "done: x"
        steps = await repo.list_steps("e2e-ok")
        assert [step.seq for step in steps] == [1, 2, 3]
        assert [step.kind for step in steps] == [
            "tool.started",
            "tool.completed",
            "reasoning.available",
        ]
        assert steps[0].tool == "terminal"
        assert steps[0].preview == "ls"
        assert steps[2].preview == "думаю"

    run(tmp_path, bridge, scenario)


def test_e2e_approval(tmp_path: Path, bridge: str) -> None:
    async def scenario(service: DelegationService, repo: SqliteTaskRepository) -> None:
        await service.delegate("e2e-approve", "approve:rm -r x")
        watcher = asyncio.create_task(service.watch("e2e-approve"))
        waiting = await until(repo, "e2e-approve", TaskStatus.WAITING_APPROVAL)
        assert waiting.approval is not None
        assert waiting.approval["command"] == "rm -r x"
        assert waiting.approval["description"] == "recursive delete"
        await service.approve("e2e-approve", "once")
        done = await asyncio.wait_for(watcher, 10)
        assert done.status == TaskStatus.SUCCEEDED
        assert done.result == "approved"

    run(tmp_path, bridge, scenario)


def test_e2e_clarify(tmp_path: Path, bridge: str) -> None:
    async def scenario(service: DelegationService, repo: SqliteTaskRepository) -> None:
        await service.delegate("e2e-clarify", "clarify:Какой?")
        watcher = asyncio.create_task(service.watch("e2e-clarify"))
        waiting = await until(repo, "e2e-clarify", TaskStatus.WAITING_ANSWER)
        assert waiting.question is not None
        assert waiting.question["question"] == "Какой?"
        assert waiting.question["choices"] == ["A", "B"]
        await service.steer("e2e-clarify", "B")
        done = await asyncio.wait_for(watcher, 10)
        assert done.status == TaskStatus.SUCCEEDED
        assert done.result == "answer: B"

    run(tmp_path, bridge, scenario)


def test_e2e_steer(tmp_path: Path, bridge: str) -> None:
    async def scenario(service: DelegationService, repo: SqliteTaskRepository) -> None:
        await service.delegate("e2e-steer", "wait:")
        watcher = asyncio.create_task(service.watch("e2e-steer"))
        await service.steer_running("e2e-steer", "слово")
        done = await asyncio.wait_for(watcher, 10)
        assert done.status == TaskStatus.SUCCEEDED
        assert done.result == "steered: слово"

    run(tmp_path, bridge, scenario)


def test_e2e_cancel(tmp_path: Path, bridge: str) -> None:
    async def scenario(service: DelegationService, repo: SqliteTaskRepository) -> None:
        await service.delegate("e2e-cancel", "wait:")
        done = await service.cancel("e2e-cancel")
        assert done.status == TaskStatus.FAILED
        assert done.error == "cancelled"

    run(tmp_path, bridge, scenario)


def test_e2e_unauthorized(tmp_path: Path, bridge: str) -> None:
    async def main() -> None:
        service, repo, backend = service_of(tmp_path, bridge, token="bad")
        try:
            with pytest.raises(Unavailable):
                await service.delegate("e2e-bad", "ok:x")
        finally:
            await backend.aclose()
            repo.close()

    asyncio.run(main())
