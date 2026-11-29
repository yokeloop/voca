import asyncio
import json
import os
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path

import httpx

from voca.config import Settings
from voca.models.model import (
    NAMES,
    PROCESS_MODELS,
    AudioServer,
    ModelError,
    ModelState,
    audio_loaded,
    load_body,
    parse_gpu,
    parse_rss,
)

Runner = Callable[[Sequence[str]], Awaitable[tuple[int, str]]]

GPU_QUERY = [
    "nvidia-smi",
    "--query-compute-apps=pid,used_memory",
    "--format=csv,noheader,nounits",
]


async def run_command(argv: Sequence[str]) -> tuple[int, str]:
    try:
        process = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
    except FileNotFoundError:
        return 127, ""
    output, _ = await process.communicate()
    return process.returncode or 0, output.decode(errors="replace")


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_proc_status(pid: int) -> str | None:
    try:
        return Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return None


def last_line(output: str) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[-1] if lines else ""


class ModelControl:
    def __init__(
        self,
        *,
        root: Path,
        llm_url: str,
        decision_url: str,
        audio: Mapping[str, AudioServer],
        transport: httpx.AsyncBaseTransport | None = None,
        run: Runner = run_command,
        alive: Callable[[int], bool] = pid_alive,
        proc_status: Callable[[int], str | None] = read_proc_status,
    ) -> None:
        self.root = root
        self.urls = {"llm": llm_url, "decision": decision_url}
        self.audio = dict(audio)
        self.transport = transport
        self.run = run
        self.alive = alive
        self.proc_status = proc_status
        self.lock = asyncio.Lock()

    @classmethod
    def from_settings(cls, settings: Settings) -> "ModelControl":
        root = settings.models.root
        return cls(
            root=root,
            llm_url=settings.llm_url.rstrip("/").removesuffix("/v1"),
            decision_url=settings.decision.url.rstrip("/"),
            audio={
                "asr": AudioServer(
                    settings.audio_url.rstrip("/"),
                    "audio",
                    root / ".local" / "server.json",
                ),
                "tts": AudioServer(
                    settings.tts_url.rstrip("/"),
                    "tts",
                    root / ".local" / "server-tts.json",
                ),
            },
        )

    def _service(self, name: str) -> str:
        if name in PROCESS_MODELS:
            return PROCESS_MODELS[name]
        return self.audio[name].service

    def _pid(self, service: str) -> int | None:
        try:
            pid = int((self.root / ".local" / "run" / f"{service}.pid").read_text())
        except (OSError, ValueError):
            return None
        return pid if self.alive(pid) else None

    def running(self, name: str) -> bool:
        return self._pid(self._service(name)) is not None

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport)

    async def _healthy(self, client: httpx.AsyncClient, url: str) -> bool:
        try:
            response = await client.get(f"{url}/health", timeout=2)
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def _audio_models(
        self, client: httpx.AsyncClient, server: AudioServer
    ) -> dict[str, bool]:
        try:
            response = await client.get(f"{server.url}/models", timeout=2)
            if response.status_code != 200:
                return {}
            return audio_loaded(response.json())
        except (httpx.HTTPError, ValueError):
            return {}

    async def status(self, names: Sequence[str] = NAMES) -> list[ModelState]:
        code, output = await self.run(GPU_QUERY)
        gpu = parse_gpu(output) if code == 0 else {}
        audio: dict[AudioServer, dict[str, bool]] = {}
        states: list[ModelState] = []
        async with self._client() as client:
            for name in names:
                service = self._service(name)
                pid = self._pid(service)
                loaded = False
                if pid is not None and name in PROCESS_MODELS:
                    loaded = await self._healthy(client, self.urls[name])
                elif pid is not None:
                    server = self.audio[name]
                    if server not in audio:
                        audio[server] = await self._audio_models(client, server)
                    loaded = audio[server].get(name) is True
                vram = gpu.get(pid) if pid is not None else None
                status = self.proc_status(pid) if pid is not None else None
                ram = parse_rss(status) if status is not None else None
                states.append(ModelState(name, service, loaded, pid, vram, ram))
        return states

    async def _script(self, script: str, service: str) -> None:
        code, output = await self.run([str(self.root / "scripts" / script), service])
        if code != 0:
            raise ModelError(
                f"{service}: scripts/{script} вернул {code}: {last_line(output)}"
            )

    async def unload(self, names: Sequence[str]) -> list[ModelState]:
        async with self.lock:
            groups: dict[AudioServer, list[str]] = {}
            for name in names:
                if name in PROCESS_MODELS:
                    if self.running(name):
                        await self._script("down.sh", PROCESS_MODELS[name])
                else:
                    groups.setdefault(self.audio[name], []).append(name)
            async with self._client() as client:
                for server, group in groups.items():
                    await self._unload_audio(client, server, group)
        return await self.status(names)

    async def _unload_audio(
        self, client: httpx.AsyncClient, server: AudioServer, names: list[str]
    ) -> None:
        if self._pid(server.service) is None:
            return
        loaded = await self._audio_models(client, server)
        ids = [name for name in names if loaded.get(name) is True]
        if not ids:
            return
        try:
            response = await client.post(
                f"{server.url}/tasks/unload_models",
                json={"model_ids": ids},
                timeout=10,
            )
        except httpx.HTTPError as error:
            raise ModelError(
                f"{server.service}: выгрузка не удалась: {error}"
            ) from None
        if response.status_code != 200:
            raise ModelError(
                f"{server.service}: выгрузка ответила {response.status_code}: "
                f"{response.text}"
            )

    async def load(self, names: Sequence[str]) -> list[ModelState]:
        async with self.lock, self._client() as client:
            for name in NAMES:
                if name not in names:
                    continue
                if name in PROCESS_MODELS:
                    if not self.running(name):
                        await self._script("up.sh", PROCESS_MODELS[name])
                else:
                    await self._load_audio(client, self.audio[name], name)
        return await self.status(names)

    async def _load_audio(
        self, client: httpx.AsyncClient, server: AudioServer, name: str
    ) -> None:
        if self._pid(server.service) is None:
            raise ModelError(
                f"{server.service} не запущен: scripts/up.sh {server.service}"
            )
        if (await self._audio_models(client, server)).get(name) is True:
            return
        try:
            config = json.loads(server.config.read_text())
        except (OSError, ValueError) as error:
            raise ModelError(f"{server.config} не читается: {error}") from None
        try:
            response = await client.post(
                f"{server.url}/models/load",
                json=load_body(config, name, server.config.name),
                timeout=60,
            )
        except httpx.HTTPError as error:
            raise ModelError(f"{name}: загрузка не удалась: {error}") from None
        if response.status_code == 403:
            raise ModelError(
                "audiocpp отказал в загрузке (403): нужен "
                f'"ui_management": true в scripts/{server.config.name}, '
                f"перезапуск {server.service}"
            )
        if response.status_code != 200:
            raise ModelError(
                f"{name}: загрузка ответила {response.status_code}: {response.text}"
            )
