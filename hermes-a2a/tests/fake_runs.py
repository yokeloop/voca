import argparse
import asyncio
import json
from typing import Any

from aiohttp import web

TERMINAL = frozenset({"completed", "failed", "interrupted", "cancelled"})
OK_EVENTS = [
    {"event": "tool.started", "seq": 1, "tool": "terminal", "preview": "ls"},
    {"event": "tool.completed", "seq": 2, "tool": "terminal"},
    {"event": "reasoning.available", "seq": 3, "text": "думаю"},
]
RUNS = web.AppKey("runs", dict[str, dict[str, Any]])
KEYS = web.AppKey("keys", dict[str, str])
LOG = web.AppKey("log", list[dict[str, Any]])
OPEN = web.AppKey("open", list[str])


def clarify_control(question: str) -> dict[str, Any]:
    return {
        "kind": "clarify",
        "prompt_id": "q1",
        "execution_generation": 1,
        "question": f'{question}\nReply "skip" to skip',
        "choices": ["A (Recommended)", "B"],
        "multi_select": False,
    }


def approval_control(command: str) -> dict[str, Any]:
    return {
        "kind": "approval",
        "prompt_id": "p1",
        "execution_generation": 1,
        "command": command,
        "description": "recursive delete",
        "choices": ["once", "session", "always", "deny"],
    }


def start(run_id: str, text: str, session_id: Any) -> dict[str, Any]:
    scenario, _, rest = text.partition(":")
    run: dict[str, Any] = {
        "run_id": run_id,
        "session_id": session_id,
        "status": "running",
        "scenario": scenario,
        "rest": rest,
        "gets": 0,
        "events": [],
        "pending_controls": [],
    }
    if scenario == "ok":
        run["events"] = [dict(event, run_id=run_id) for event in OK_EVENTS]
    elif scenario == "approve":
        run["status"] = "waiting_for_approval"
        run["pending_controls"] = [approval_control(rest)]
    elif scenario == "clarify":
        run["pending_controls"] = [clarify_control(rest)]
    elif scenario == "unknown":
        run["status"] = "unknown"
        run["admission_id"] = "a1"
        run["execution_generation"] = 1
    return run


def view(run: dict[str, Any]) -> dict[str, Any]:
    body = {
        key: value
        for key, value in run.items()
        if key not in ("scenario", "rest", "gets", "events", "streamed")
    }
    if not body["pending_controls"]:
        del body["pending_controls"]
    return body


def finish(run: dict[str, Any], output: str) -> None:
    run["status"] = "completed"
    run["output"] = output
    run["pending_controls"] = []


def make_app(key: str = "k") -> web.Application:
    app = web.Application()
    app[RUNS] = {}
    app[KEYS] = {}
    app[LOG] = []
    app[OPEN] = []

    @web.middleware
    async def auth(request: web.Request, handler: Any) -> web.StreamResponse:
        body: Any = None
        if request.can_read_body:
            body = await request.json()
        app[LOG].append(
            {
                "method": request.method,
                "path": request.path,
                "headers": dict(request.headers),
                "query": dict(request.query),
                "json": body,
            }
        )
        authorized = request.headers.get("Authorization") == f"Bearer {key}"
        if request.path != "/health" and not authorized:
            return web.json_response({"error": {"code": "unauthorized"}}, status=401)
        response: web.StreamResponse = await handler(request)
        return response

    app.middlewares.append(auth)

    def run_of(request: web.Request) -> dict[str, Any]:
        run = app[RUNS].get(request.match_info["run_id"])
        if run is None:
            raise web.HTTPNotFound(
                text=json.dumps({"error": {"code": "not_found"}}),
                content_type="application/json",
            )
        return run

    def conflict(code: str) -> web.Response:
        return web.json_response({"error": {"code": code}}, status=409)

    async def create(request: web.Request) -> web.Response:
        body = await request.json()
        text = str(body.get("input", ""))
        if text.startswith("reject:"):
            return web.json_response({"error": {"code": "busy"}}, status=503)
        idempotency = request.headers.get("Idempotency-Key", "")
        run_id = app[KEYS].get(idempotency)
        if run_id is None:
            run_id = f"run_{len(app[RUNS]) + 1}"
            app[RUNS][run_id] = start(run_id, text, body.get("session_id"))
            if idempotency:
                app[KEYS][idempotency] = run_id
        return web.json_response({"run_id": run_id, "status": "started"}, status=202)

    async def get(request: web.Request) -> web.Response:
        run = run_of(request)
        run["gets"] += 1
        if run["scenario"] == "ok" and run["status"] == "running":
            if run["gets"] >= 2 or run.get("streamed"):
                finish(run, f"done: {run['rest']}")
        elif run["scenario"] == "unknown" and run.get("resolved"):
            run["resolved"] -= 1
            if run["resolved"] == 0:
                finish(run, "resolved")
        return web.json_response(view(run))

    async def stop(request: web.Request) -> web.Response:
        run = run_of(request)
        if run["scenario"] == "stopped" or run["status"] in TERMINAL:
            return conflict("not_stoppable")
        run["status"] = "cancelled"
        run["pending_controls"] = []
        return web.json_response(view(run))

    async def approval(request: web.Request) -> web.Response:
        run = run_of(request)
        body = await request.json()
        controls = [
            control
            for control in run["pending_controls"]
            if control["kind"] == "approval"
            and control["prompt_id"] == body.get("request_id")
            and control["execution_generation"] == body.get("execution_generation")
        ]
        if run["status"] != "waiting_for_approval" or not controls:
            return conflict("approval_not_pending")
        finish(run, "denied" if body.get("choice") == "deny" else "approved")
        return web.json_response({"status": "ok"})

    async def clarify(request: web.Request) -> web.Response:
        run = run_of(request)
        body = await request.json()
        pending = [c for c in run["pending_controls"] if c["kind"] == "clarify"]
        if not pending:
            return web.json_response({"status": "already_resolved"})
        if pending[0]["prompt_id"] != body.get("request_id"):
            return conflict("clarify_not_pending")
        finish(run, f"answer: {body.get('answer')}")
        return web.json_response({"status": "ok"})

    async def steer(request: web.Request) -> web.Response:
        run = run_of(request)
        body = await request.json()
        if run["status"] != "running" or run["pending_controls"]:
            return conflict("not_steerable")
        finish(run, f"steered: {body.get('input')}")
        return web.json_response({"status": "ok"})

    async def resolve(request: web.Request) -> web.Response:
        run = run_of(request)
        if run["status"] != "unknown":
            return conflict("not_unknown")
        run["status"] = "running"
        run["resolved"] = 2
        return web.json_response({"status": "ok"})

    async def events(request: web.Request) -> web.StreamResponse:
        run = run_of(request)
        last_seq = int(request.query.get("last_seq", "0"))
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        app[OPEN].append(run["run_id"])
        try:
            while True:
                for event in run["events"]:
                    if event["seq"] > last_seq:
                        last_seq = event["seq"]
                        await response.write(f"data: {json.dumps(event)}\n\n".encode())
                if run["scenario"] == "ok":
                    run["streamed"] = True
                    if run["status"] == "running":
                        finish(run, f"done: {run['rest']}")
                if run["status"] in TERMINAL:
                    break
                await response.write(b": keepalive\n\n")
                await asyncio.sleep(0.02)
        finally:
            app[OPEN].remove(run["run_id"])
        await response.write_eof()
        return response

    async def health(_: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    app.router.add_post("/v1/runs", create)
    app.router.add_get("/v1/runs/{run_id}", get)
    app.router.add_post("/v1/runs/{run_id}/stop", stop)
    app.router.add_post("/v1/runs/{run_id}/approval", approval)
    app.router.add_post("/v1/runs/{run_id}/clarify", clarify)
    app.router.add_post("/v1/runs/{run_id}/steer", steer)
    app.router.add_post("/v1/runs/{run_id}/resolve-unknown", resolve)
    app.router.add_get("/v1/runs/{run_id}/events", events)
    app.router.add_get("/health", health)
    return app


async def serve(port: int, key: str) -> None:
    runner = web.AppRunner(make_app(key), access_log=None, handler_cancellation=True)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    print(f"listening http://127.0.0.1:{runner.addresses[0][1]}", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--key", default="k")
    args = parser.parse_args()
    try:
        asyncio.run(serve(args.port, args.key))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
