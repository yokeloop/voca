import pytest

from voca.models.model import (
    NAMES,
    ModelError,
    ModelState,
    UnknownModel,
    audio_loaded,
    load_body,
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
    assert load_body(SERVER_JSON, "tts") == {
        "id": "tts",
        "path": "/m/tts.gguf",
        "family": "supertonic",
        "task": "tts",
        "mode": "streaming",
    }
    with pytest.raises(ModelError, match="vad нет в server.json"):
        load_body(SERVER_JSON, "vad")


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
