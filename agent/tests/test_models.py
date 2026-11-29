import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

import httpx
import pytest

from voca.config import Settings
from voca.models.control import ModelControl
from voca.models.model import (
    NAMES,
    AudioServer,
    ModelError,
    ModelState,
    UnknownModel,
    audio_loaded,
    load_body,
    model_line,
    parse_gpu,
    parse_rss,
    resolve,
    view,
)

SERVER_JSON = {
    "host": "127.0.0.1",
    "port": 8082,
    "ui": False,
    "ui_management": True,
    "models": [
        {
            "id": "asr",
            "family": "parakeet_tdt",
            "path": "/m/asr.gguf",
            "task": "asr",
            "mode": "offline",
        },
        {
            "id": "tts",
            "family": "supertonic",
            "path": "/m/tts.gguf",
            "task": "tts",
            "mode": "streaming",
            "default_voice_preset": {"voice_id": "F4"},
        },
    ],
}

SERVER_TTS_JSON = {
    "host": "127.0.0.1",
    "port": 8085,
    "ui": False,
    "ui_management": True,
    "models": [
        {
            "id": "tts",
            "family": "qwen3_tts",
            "path": "/m/qwen3.gguf",
            "task": "tts",
            "mode": "streaming",
            "session_options": {"qwen3_tts.perf_mode": "cuda_perf"},
            "voice_presets": {
                "clone-perf": {
                    "voice_ref": "/v/f2.wav",
                    "reference_text": "Текст образца.",
                    "options": {"seed": 42},
                }
            },
            "default_voice_preset": "clone-perf",
        },
    ],
}


def test_resolve() -> None:
    assert resolve([]) == NAMES
    assert resolve(["all"]) == NAMES
    assert resolve(["tts", "llm", "tts"]) == ("llm", "tts")
    with pytest.raises(UnknownModel, match="неизвестная модель gpu"):
        resolve(["gpu"])


def test_parse_gpu() -> None:
    assert parse_gpu("4242, 3788\n77, 1290\n\nbad\n") == {4242: 3788, 77: 1290}


def test_parse_rss() -> None:
    assert parse_rss("Name:\tllama-server\nVmRSS:\t 2170880 kB\n") == 2120
    assert parse_rss("Name:\tllama-server\n") is None


def test_audio_loaded() -> None:
    body = {
        "object": "list",
        "data": [{"id": "asr", "loaded": True}, {"id": "tts", "loaded": False}],
    }
    assert audio_loaded(body) == {"asr": True, "tts": False}
    assert audio_loaded([]) == {}


def test_load_body() -> None:
    assert load_body(SERVER_TTS_JSON, "tts", "server-tts.json") == {
        "id": "tts",
        "path": "/m/qwen3.gguf",
        "family": "qwen3_tts",
        "task": "tts",
        "mode": "streaming",
        "session_options": {"qwen3_tts.perf_mode": "cuda_perf"},
    }
    assert "session_options" not in load_body(SERVER_JSON, "asr", "server.json")
    with pytest.raises(ModelError, match="vad нет в server.json"):
        load_body(SERVER_JSON, "vad", "server.json")
    with pytest.raises(ModelError, match="asr нет в server-tts.json"):
        load_body(SERVER_TTS_JSON, "asr", "server-tts.json")


def test_view() -> None:
    states = [
        ModelState("llm", "llm", True, 11, 3788, 2600),
        ModelState("tts", "audio", False, None, None, None),
    ]
    body = view(states)
    assert body == {
        "models": [
            {
                "name": "llm",
                "service": "llm",
                "loaded": True,
                "pid": 11,
                "vram_mib": 3788,
                "ram_mib": 2600,
            },
            {
                "name": "tts",
                "service": "audio",
                "loaded": False,
                "pid": None,
                "vram_mib": None,
                "ram_mib": None,
            },
        ]
    }
    models = body["models"]
    assert isinstance(models, list)
    assert list(models[0]) == [
        "name",
        "service",
        "loaded",
        "pid",
        "vram_mib",
        "ram_mib",
    ]


class Env:
    def __init__(
        self,
        root: Path,
        pids: dict[str, int],
        *,
        alive: set[int] | None = None,
        health: dict[str, int] | None = None,
        audio: dict[str, bool] | None = None,
        gpu: str = "",
        rss: dict[int, int] | None = None,
        responses: dict[str, int] | None = None,
        script_result: tuple[int, str] = (0, ""),
    ) -> None:
        self.root = root
        run_dir = root / ".local" / "run"
        run_dir.mkdir(parents=True)
        for service, pid in pids.items():
            (run_dir / f"{service}.pid").write_text(f"{pid}\n")
        (root / ".local" / "server.json").write_text(json.dumps(SERVER_JSON))
        (root / ".local" / "server-tts.json").write_text(json.dumps(SERVER_TTS_JSON))
        self.live = set(pids.values()) if alive is None else alive
        self.health = health or {}
        self.audio = audio or {}
        self.gpu = gpu
        self.rss = rss or {}
        self.responses = responses or {}
        self.script_result = script_result
        self.commands: list[list[str]] = []
        self.requests: list[httpx.Request] = []

    async def run(self, argv: Sequence[str]) -> tuple[int, str]:
        if argv[0] == "nvidia-smi":
            return 0, self.gpu
        self.commands.append(list(argv))
        return self.script_result

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/health":
            return httpx.Response(self.health.get(request.url.host, 200))
        if request.url.path == "/v1/models":
            data = [{"id": id, "loaded": loaded} for id, loaded in self.audio.items()]
            return httpx.Response(200, json={"object": "list", "data": data})
        return httpx.Response(self.responses.get(request.url.path, 200), json={})

    def proc_status(self, pid: int) -> str | None:
        if pid not in self.rss:
            return None
        return f"Name:\tx\nVmRSS:\t {self.rss[pid] * 1024} kB\n"

    def control(self, split: bool = False) -> ModelControl:
        server = AudioServer(
            "http://audio/v1", "audio", self.root / ".local" / "server.json"
        )
        tts = server
        if split:
            tts = AudioServer(
                "http://tts/v1", "tts", self.root / ".local" / "server-tts.json"
            )
        return ModelControl(
            root=self.root,
            llm_url="http://llm",
            decision_url="http://decision",
            audio={"asr": server, "tts": tts},
            transport=httpx.MockTransport(self.handler),
            run=self.run,
            alive=lambda pid: pid in self.live,
            proc_status=self.proc_status,
        )


def paths(env: Env, method: str) -> list[str]:
    return [r.url.path for r in env.requests if r.method == method]


def test_status_reads_live_state(tmp_path: Path) -> None:
    env = Env(
        tmp_path,
        {"llm": 11, "decision": 12, "audio": 13},
        health={"llm": 200, "decision": 503},
        audio={"asr": True, "tts": False},
        gpu="11, 3788\n",
        rss={11: 2600},
    )
    states = asyncio.run(env.control().status())
    assert states == [
        ModelState("llm", "llm", True, 11, 3788, 2600),
        ModelState("decision", "decision", False, 12, None, None),
        ModelState("asr", "audio", True, 13, None, None),
        ModelState("tts", "audio", False, 13, None, None),
    ]
    assert paths(env, "GET").count("/v1/models") == 1


def test_status_without_pid_files(tmp_path: Path) -> None:
    env = Env(tmp_path, {})
    states = asyncio.run(env.control().status())
    assert [state.name for state in states] == list(NAMES)
    assert all(not state.loaded and state.pid is None for state in states)
    assert env.requests == []


def test_unload_process_runs_down_sh(tmp_path: Path) -> None:
    env = Env(tmp_path, {"llm": 11})
    control = env.control()
    asyncio.run(control.unload(["llm"]))
    assert env.commands == [[str(tmp_path / "scripts" / "down.sh"), "llm"]]
    env.live.clear()
    asyncio.run(control.unload(["llm"]))
    assert len(env.commands) == 1


def test_unload_audio_posts_unload_models(tmp_path: Path) -> None:
    env = Env(tmp_path, {"audio": 13}, audio={"asr": True, "tts": True})
    asyncio.run(env.control().unload(["asr", "tts"]))
    posts = [r for r in env.requests if r.method == "POST"]
    assert [r.url.path for r in posts] == ["/v1/tasks/unload_models"]
    assert json.loads(posts[0].content) == {"model_ids": ["asr", "tts"]}


def test_load_order_and_up_sh(tmp_path: Path) -> None:
    env = Env(tmp_path, {"audio": 13}, audio={"asr": False, "tts": False})
    asyncio.run(env.control().load(NAMES))
    up = str(tmp_path / "scripts" / "up.sh")
    assert env.commands == [[up, "llm"], [up, "decision"]]
    posts = [r for r in env.requests if r.method == "POST"]
    assert [r.url.path for r in posts] == ["/v1/models/load", "/v1/models/load"]
    assert [json.loads(r.content) for r in posts] == [
        load_body(SERVER_JSON, "asr", "server.json"),
        load_body(SERVER_JSON, "tts", "server.json"),
    ]


def test_load_audio_403(tmp_path: Path) -> None:
    env = Env(
        tmp_path,
        {"audio": 13},
        audio={"asr": False},
        responses={"/v1/models/load": 403},
    )
    with pytest.raises(ModelError, match="ui_management"):
        asyncio.run(env.control().load(["asr"]))


def test_tts_on_its_own_server(tmp_path: Path) -> None:
    env = Env(tmp_path, {"audio": 13, "tts": 14}, audio={"tts": False})
    control = env.control(split=True)
    asyncio.run(control.load(["tts"]))
    posts = [r for r in env.requests if r.method == "POST"]
    assert [(r.url.host, r.url.path) for r in posts] == [("tts", "/v1/models/load")]
    assert json.loads(posts[0].content) == load_body(
        SERVER_TTS_JSON, "tts", "server-tts.json"
    )
    states = asyncio.run(control.status(["asr", "tts"]))
    assert [(state.service, state.pid) for state in states] == [
        ("audio", 13),
        ("tts", 14),
    ]


def test_load_tts_403_names_its_template(tmp_path: Path) -> None:
    env = Env(
        tmp_path,
        {"audio": 13, "tts": 14},
        audio={"tts": False},
        responses={"/v1/models/load": 403},
    )
    with pytest.raises(ModelError, match="scripts/server-tts.json"):
        asyncio.run(env.control(split=True).load(["tts"]))


def test_load_audio_down(tmp_path: Path) -> None:
    env = Env(tmp_path, {"audio": 13}, alive=set())
    with pytest.raises(ModelError, match="scripts/up.sh audio"):
        asyncio.run(env.control().load(["tts"]))


def test_up_sh_failure(tmp_path: Path) -> None:
    env = Env(tmp_path, {}, script_result=(1, "старт\nllm не ответил за 120 с\n"))
    with pytest.raises(ModelError, match="llm не ответил за 120 с"):
        asyncio.run(env.control().load(["llm"]))


def test_from_settings_two_audio_servers() -> None:
    control = ModelControl.from_settings(
        Settings(audio_url="http://h:9/v1/", tts_url="http://h:5/v1/")
    )
    asr = control.audio["asr"]
    tts = control.audio["tts"]
    assert (asr.url, asr.service, asr.config.name) == (
        "http://h:9/v1",
        "audio",
        "server.json",
    )
    assert (tts.url, tts.service, tts.config.name) == (
        "http://h:5/v1",
        "tts",
        "server-tts.json",
    )


def test_model_line() -> None:
    assert model_line(ModelState("llm", "llm", True, 11, 3788, 2600)) == (
        "llm\tloaded\tpid 11\tvram 3788 MiB\tram 2600 MiB"
    )
    assert model_line(ModelState("tts", "audio", False, None, None, None)) == (
        "tts\tunloaded\tpid -\tvram - MiB\tram - MiB"
    )
