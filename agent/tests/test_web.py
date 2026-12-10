import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer
from livekit import api

from voca.app.web import create_app
from voca.config import Settings
from voca.models.model import NAMES, ModelError, Models, ModelState


@pytest.fixture(autouse=True)
def state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "state"
    monkeypatch.setenv("VOCA_STATE_DIR", str(path))
    return path


def events(state: Path) -> list[dict[str, object]]:
    path = state / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def make_dist(tmp_path: Path) -> Path:
    (tmp_path / "index.html").write_text("<!doctype html><title>VOCA</title>")
    return tmp_path


def run(
    settings: Settings,
    dist: Path,
    scenario: Callable[[TestClient[object, object]], Awaitable[None]],
    models: Models | None = None,
) -> None:
    async def main() -> None:
        app = create_app(settings, dist, models)
        async with TestClient(TestServer(app)) as client:
            await scenario(client)

    asyncio.run(main())


def test_healthz(tmp_path: Path) -> None:
    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.get("/healthz")
        assert response.status == 200
        assert await response.json() == {"status": "ok"}

    run(Settings(), make_dist(tmp_path), scenario)


def test_index(tmp_path: Path) -> None:
    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.get("/")
        assert response.status == 200
        assert "<title>VOCA</title>" in await response.text()

    run(Settings(), make_dist(tmp_path), scenario)


def test_root_file(tmp_path: Path) -> None:
    dist = make_dist(tmp_path)
    (dist / "lab.html").write_text("<!doctype html><title>VOCA · глаз</title>")

    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.get("/lab.html")
        assert response.status == 200
        assert "<title>VOCA · глаз</title>" in await response.text()

    run(Settings(), dist, scenario)


def test_pwa_files(tmp_path: Path) -> None:
    dist = make_dist(tmp_path)
    png = b"\x89PNG\r\n\x1a\n"
    files = {
        "manifest.webmanifest": (b'{"name": "VOCA"}', "application/manifest+json"),
        "sw.js": (b'self.addEventListener("install", () => {});', "text/javascript"),
        "icon-192.png": (png, "image/png"),
        "icon-512.png": (png, "image/png"),
        "icon-maskable-512.png": (png, "image/png"),
        "apple-touch-icon.png": (png, "image/png"),
    }
    for name, (body, _) in files.items():
        (dist / name).write_bytes(body)

    async def scenario(client: TestClient[object, object]) -> None:
        for name, (body, content_type) in files.items():
            response = await client.get(f"/{name}")
            assert response.status == 200
            assert response.content_type == content_type
            assert await response.read() == body

    run(Settings(), dist, scenario)


def test_root_file_outside_whitelist(tmp_path: Path) -> None:
    dist = make_dist(tmp_path)
    (dist / "lab.html").write_text("<!doctype html><title>VOCA · глаз</title>")
    (dist / "other.html").write_text("<!doctype html><title>other</title>")

    async def scenario(client: TestClient[object, object]) -> None:
        assert (await client.get("/other.html")).status == 404
        assert (await client.get("/x/../other.html")).status == 404
        assert (await client.get("/lab.html")).status == 200

    run(Settings(), dist, scenario)


def test_root_file_missing(tmp_path: Path) -> None:
    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.get("/lab.html")
        assert response.status == 404

    run(Settings(), make_dist(tmp_path), scenario)


def test_token(tmp_path: Path) -> None:
    settings = Settings(
        public_livekit_url="wss://voca.example",
        livekit_api_key="devkey",
        livekit_api_secret="secret",
    )

    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.post("/api/token", json={"device": "phone"})
        assert response.status == 200
        body = await response.json()
        assert body["url"] == "wss://voca.example"
        claims = api.TokenVerifier("devkey", "secret").verify(body["token"])
        assert claims.identity == "user-phone"
        assert claims.video.room == "voca"
        assert claims.video.room_join is True
        assert [d.agent_name for d in claims.room_config.agents] == ["voca"]

    run(settings, make_dist(tmp_path), scenario)


def test_token_rejects_bad_device(tmp_path: Path) -> None:
    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.post("/api/token", json={"device": "Bad Name"})
        assert response.status == 400

    run(Settings(), make_dist(tmp_path), scenario)


def test_missing_dist(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="pnpm --dir web build"):
        create_app(Settings(), tmp_path)


class FakeModels:
    def __init__(self, error: ModelError | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def running(self, name: str) -> bool:
        return True

    def states(self, names: Sequence[str]) -> list[ModelState]:
        return [ModelState(name, name, True, 1, None, None) for name in names]

    async def status(self, names: Sequence[str] = NAMES) -> list[ModelState]:
        return self.states(names)

    async def unload(self, names: Sequence[str]) -> list[ModelState]:
        self.calls.append(("unload", tuple(names)))
        if self.error is not None:
            raise self.error
        return self.states(names)

    async def load(self, names: Sequence[str]) -> list[ModelState]:
        self.calls.append(("load", tuple(names)))
        if self.error is not None:
            raise self.error
        return self.states(names)


def test_models_status(tmp_path: Path, state_dir: Path) -> None:
    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.get("/api/models")
        assert response.status == 200
        body = await response.json()
        assert [model["name"] for model in body["models"]] == list(NAMES)

    run(Settings(), make_dist(tmp_path), scenario, FakeModels())
    assert events(state_dir) == []


def test_models_unload_all(tmp_path: Path, state_dir: Path) -> None:
    models = FakeModels()

    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.post("/api/models/unload")
        assert response.status == 200
        assert len((await response.json())["models"]) == 4

    run(Settings(), make_dist(tmp_path), scenario, models)
    assert models.calls == [("unload", NAMES)]
    rows = events(state_dir)
    assert len(rows) == 1
    assert rows[0]["kind"] == "models"
    assert rows[0]["action"] == "unload"
    assert rows[0]["by"] == "web"
    assert rows[0]["session"] == "web"
    assert rows[0]["names"] == list(NAMES)
    assert rows[0]["error"] is None


def test_models_load_one(tmp_path: Path) -> None:
    models = FakeModels()

    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.post("/api/models/decision/load")
        assert response.status == 200

    run(Settings(), make_dist(tmp_path), scenario, models)
    assert models.calls == [("load", ("decision",))]


def test_models_unknown_name(tmp_path: Path, state_dir: Path) -> None:
    models = FakeModels()

    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.post("/api/models/gpu/unload")
        assert response.status == 404
        assert "неизвестная модель gpu" in (await response.json())["error"]

    run(Settings(), make_dist(tmp_path), scenario, models)
    assert models.calls == []
    assert events(state_dir) == []


def test_models_error_is_502(tmp_path: Path, state_dir: Path) -> None:
    models = FakeModels(ModelError("llm: scripts/up.sh вернул 1: нет ответа"))

    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.post("/api/models/llm/load")
        assert response.status == 502
        body = await response.json()
        assert body["error"] == "llm: scripts/up.sh вернул 1: нет ответа"
        assert [model["name"] for model in body["models"]] == ["llm"]

    run(Settings(), make_dist(tmp_path), scenario, models)
    rows = events(state_dir)
    assert len(rows) == 1
    assert rows[0]["action"] == "load"
    assert rows[0]["names"] == ["llm"]
    assert rows[0]["error"] == "llm: scripts/up.sh вернул 1: нет ответа"


def test_models_event_failure_keeps_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setenv("VOCA_STATE_DIR", str(tmp_path / "file" / "state"))
    dist = tmp_path / "dist"
    dist.mkdir()
    models = FakeModels()

    async def scenario(client: TestClient[object, object]) -> None:
        response = await client.post("/api/models/unload")
        assert response.status == 200
        assert len((await response.json())["models"]) == 4

    run(Settings(), make_dist(dist), scenario, models)
    assert models.calls == [("unload", NAMES)]
    assert "событие models не записано" in capsys.readouterr().err
