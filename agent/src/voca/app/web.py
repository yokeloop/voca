import re
from collections.abc import Awaitable, Callable
from pathlib import Path

from aiohttp import web
from livekit import api

from voca.app.dispatch import AGENT_NAME, ROOM
from voca.config import Settings
from voca.models.control import ModelControl
from voca.models.model import ModelError, Models, UnknownModel, resolve, view
from voca.telemetry.jsonl import append_event

DEVICE_RE = re.compile(r"^[a-z0-9-]{1,32}$")
ROOT_FILES = (
    "lab.html",
    "manifest.webmanifest",
    "sw.js",
    "icon-192.png",
    "icon-512.png",
    "icon-maskable-512.png",
    "apple-touch-icon.png",
)


def default_dist_dir() -> Path:
    return Path(__file__).resolve().parents[4] / "web" / "dist"


def create_app(
    settings: Settings, dist_dir: Path, models: Models | None = None
) -> web.Application:
    index = dist_dir / "index.html"
    if not index.is_file():
        raise FileNotFoundError(
            f"{dist_dir}/index.html not found; build the page: pnpm --dir web build"
        )
    control = models if models is not None else ModelControl.from_settings(settings)
    events = settings.state_dir / "events.jsonl"

    async def healthz(request: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def token(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            body = None
        device = body.get("device") if isinstance(body, dict) else None
        if not isinstance(device, str) or not DEVICE_RE.match(device):
            return web.json_response(
                {"error": "device must match ^[a-z0-9-]{1,32}$"}, status=400
            )
        jwt = (
            api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
            .with_identity(f"user-{device}")
            .with_grants(api.VideoGrants(room_join=True, room=ROOM))
            .with_room_config(
                api.RoomConfiguration(
                    agents=[api.RoomAgentDispatch(agent_name=AGENT_NAME)]
                )
            )
            .to_jwt()
        )
        return web.json_response({"token": jwt, "url": settings.public_livekit_url})

    async def models_status(request: web.Request) -> web.Response:
        return web.json_response(view(await control.status()))

    async def models_action(request: web.Request) -> web.Response:
        action = request.path.rsplit("/", 1)[-1]
        name = request.match_info.get("name")
        try:
            names = resolve([name] if name else [])
        except UnknownModel as error:
            return web.json_response({"error": str(error)}, status=404)
        try:
            if action == "unload":
                states = await control.unload(names)
            else:
                states = await control.load(names)
        except ModelError as error:
            append_event(
                events,
                "web",
                "models",
                action=action,
                by="web",
                names=list(names),
                error=str(error),
            )
            return web.json_response(
                {"error": str(error), **view(await control.status(names))}, status=502
            )
        append_event(
            events,
            "web",
            "models",
            action=action,
            by="web",
            names=list(names),
            error=None,
        )
        return web.json_response(view(states))

    async def page(request: web.Request) -> web.FileResponse:
        return web.FileResponse(index)

    def root_file(path: Path) -> Callable[[web.Request], Awaitable[web.FileResponse]]:
        async def handler(request: web.Request) -> web.FileResponse:
            return web.FileResponse(path)

        return handler

    app = web.Application()
    app.router.add_get("/healthz", healthz)
    app.router.add_post("/api/token", token)
    app.router.add_get("/api/models", models_status)
    app.router.add_post("/api/models/unload", models_action)
    app.router.add_post("/api/models/load", models_action)
    app.router.add_post("/api/models/{name}/unload", models_action)
    app.router.add_post("/api/models/{name}/load", models_action)
    app.router.add_get("/", page)
    for name in ROOT_FILES:
        app.router.add_get(f"/{name}", root_file(dist_dir / name))
    assets = dist_dir / "assets"
    if assets.is_dir():
        app.router.add_static("/assets", assets)
    return app
