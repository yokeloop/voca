import argparse
import asyncio
import os
import sys
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from aiohttp import web

from voca.app.web import create_app, default_dist_dir
from voca.config import Settings, config_path

if TYPE_CHECKING:
    from voca.delegation.model import Task


def archive_search(path: Path, query: str, limit: int) -> None:
    from voca.session.store import SearchError, SessionStore, StoreError

    try:
        store = SessionStore.open_readonly(path)
        try:
            hits = store.search(query, limit)
        finally:
            store.close()
    except SearchError as error:
        print(f"voca archive: неверный запрос: {error}", file=sys.stderr)
        sys.exit(2)
    except StoreError as error:
        print(f"voca archive: {error}", file=sys.stderr)
        sys.exit(2)
    for hit in hits:
        snippet = hit.snippet.replace("\n", " ")
        print(
            f"{hit.id}\t{datetime.fromtimestamp(hit.at):%Y-%m-%d %H:%M}\t{hit.kind}\t{snippet}"
        )


def task_printer() -> Callable[["Task"], None]:
    shown: dict[str, str] = {}

    def print_task(task: "Task") -> None:
        line = f"{task.tool_call_id}\t{task.status}\t{task.run_id or '-'}"
        if task.stop_requested_at is not None:
            line += "\tstop"
            if task.stop_reason is not None:
                line += f" {task.stop_reason}"
        if task.status == "waiting_approval" and task.approval is not None:
            line += (
                f"\n  description: {task.approval.get('description')}"
                f"\n  command: {task.approval.get('command')}"
                f"\n  choices: {', '.join(map(str, task.approval.get('choices') or []))}"
            )
        if task.status == "waiting_answer" and task.question is not None:
            line += (
                f"\n  question: {task.question.get('question')}"
                f"\n  choices: {', '.join(map(str, task.question.get('choices') or []))}"
            )
        if shown.get(task.tool_call_id) != line:
            shown[task.tool_call_id] = line
            print(line, flush=True)

    return print_task


def print_outcome(task: "Task") -> int:
    if task.status == "succeeded":
        print("result:")
        print(task.result or "")
        return 0
    if task.status == "failed":
        print(f"error: {task.error}")
        return 1
    return 1


async def bench_delegate(settings: Settings, args: argparse.Namespace) -> int:
    from voca.delegation.a2a import connect
    from voca.delegation.ports import (
        ApprovalNotActive,
        DelegationError,
        NotSteerable,
        TaskNotFound,
        TaskNotOpen,
        Unavailable,
    )
    from voca.delegation.service import DelegationService
    from voca.delegation.sqlite import SqliteTaskRepository, TaskStoreError

    backends = await connect(settings.delegation_agents(), os.environ)
    if not backends:
        print(
            "voca bench: нет агента делегирования (карточка или ключ)", file=sys.stderr
        )
        return 2
    try:
        repo = SqliteTaskRepository.open(settings.delegation.path)
    except TaskStoreError as error:
        for backend in backends:
            await backend.aclose()
        print(f"voca bench: {error}", file=sys.stderr)
        return 2
    print_task = task_printer()
    service = DelegationService(
        repo,
        backends[0],
        agents={backend.name: backend for backend in backends},
        run_timeout=args.timeout or settings.delegation.run_timeout,
        answer_timeout=settings.delegation.answer_timeout_s,
        on_change=print_task,
    )
    try:
        if args.approve:
            try:
                await service.approve(args.key, args.approve)
            except TaskNotFound:
                print(f"voca bench: нет задачи {args.key}", file=sys.stderr)
                return 2
            except ApprovalNotActive:
                print("voca bench: запрос подтверждения не активен", file=sys.stderr)
                return 1
            except DelegationError as error:
                print(f"voca bench: {error}", file=sys.stderr)
                return 1
            print(f"approval: {args.approve} отправлено")
            return 0
        if args.answer is not None:
            found = await repo.get(args.key)
            if found is None:
                print(f"voca bench: нет задачи {args.key}", file=sys.stderr)
                return 2
            if found.status != "waiting_answer":
                print("voca bench: вопроса нет", file=sys.stderr)
                return 1
            try:
                await service.steer(args.key, args.answer)
            except DelegationError as error:
                print(f"voca bench: {error}", file=sys.stderr)
                return 1
            print("answer: отправлено")
            return 0
        if args.steer is not None:
            try:
                await service.steer_running(args.key, args.steer)
            except TaskNotFound:
                print(f"voca bench: нет задачи {args.key}", file=sys.stderr)
                return 2
            except NotSteerable:
                print("voca bench: задача не выполняется", file=sys.stderr)
                return 1
            except DelegationError as error:
                print(f"voca bench: {error}", file=sys.stderr)
                return 1
            print("steer: отправлено")
            return 0
        if args.cancel:
            try:
                task = await service.cancel(args.key)
            except TaskNotFound:
                print(f"voca bench: нет задачи {args.key}", file=sys.stderr)
                return 2
            except TaskNotOpen:
                print("voca bench: задача уже закрыта", file=sys.stderr)
                return 1
            print_task(task)
            return print_outcome(task)
        if args.recover:
            code = 0
            for task in await service.recover():
                print_task(task)
                if print_outcome(task):
                    code = 1
                if task.tool_call_id.startswith("cli-"):
                    await service.mark_delivered(task.tool_call_id)
            return code
        key = args.key or f"cli-{uuid.uuid4().hex}"
        print(f"key: {key}", flush=True)
        try:
            task = await service.delegate(key, args.text, agent=args.agent)
        except Unavailable as error:
            print(f"voca bench: делегирование недоступно ({error})", file=sys.stderr)
            return 1
        if task.is_open:
            task = await service.watch(key)
        print_task(task)
        if key.startswith("cli-") and task.delivered_at is None and not task.is_open:
            await service.mark_delivered(key)
        return print_outcome(task)
    finally:
        for backend in backends:
            await backend.aclose()
        repo.close()


async def models_command(settings: Settings, args: argparse.Namespace) -> int:
    from voca.models.control import ModelControl
    from voca.models.model import ModelError, UnknownModel, model_line, resolve
    from voca.telemetry.jsonl import append_event

    if args.action != "status" and not args.names:
        print("voca models: назовите модели или all", file=sys.stderr)
        return 2
    try:
        names = resolve(args.names)
    except UnknownModel as error:
        print(f"voca models: {error}", file=sys.stderr)
        return 2
    control = ModelControl.from_settings(settings)
    events = settings.state_dir / "events.jsonl"
    code = 0
    try:
        if args.action == "unload":
            states = await control.unload(names)
        elif args.action == "load":
            states = await control.load(names)
        else:
            states = await control.status(names)
    except ModelError as error:
        print(f"voca models: {error}", file=sys.stderr)
        if args.action in ("unload", "load"):
            append_event(
                events,
                "cli",
                "models",
                action=args.action,
                by="cli",
                names=list(names),
                error=str(error),
            )
        states = await control.status(names)
        code = 1
    else:
        if args.action in ("unload", "load"):
            append_event(
                events,
                "cli",
                "models",
                action=args.action,
                by="cli",
                names=list(names),
                error=None,
            )
    for state in states:
        print(model_line(state))
    return code


def main() -> None:
    parser = argparse.ArgumentParser(prog="voca")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("web", help="serve the page and the token endpoint")
    agent = commands.add_parser("agent", help="run the LiveKit agent worker")
    agent.add_argument("mode", choices=["dev", "start", "console"])
    agent.add_argument("rest", nargs=argparse.REMAINDER)
    archive = commands.add_parser("archive", help="search the session archive")
    archive_commands = archive.add_subparsers(dest="archive_command", required=True)
    search = archive_commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=20)
    bench = commands.add_parser("bench", help="stand tools without the voice")
    bench_commands = bench.add_subparsers(dest="bench_command", required=True)
    delegate = bench_commands.add_parser("delegate")
    delegate.add_argument("text", nargs="?")
    delegate.add_argument("--key")
    delegate.add_argument("--recover", action="store_true")
    delegate.add_argument("--timeout", type=float)
    delegate.add_argument("--approve", choices=["once", "deny"])
    delegate.add_argument("--answer")
    delegate.add_argument("--steer")
    delegate.add_argument("--cancel", action="store_true")
    delegate.add_argument("--agent")
    models = commands.add_parser(
        "models", help="show, unload and load the agent's models"
    )
    models.add_argument(
        "action", nargs="?", default="status", choices=["status", "unload", "load"]
    )
    models.add_argument("names", nargs="*")
    args = parser.parse_args()
    if args.command == "agent":
        from voca.app.worker import run

        run(args.mode, args.rest)
        return
    if args.command == "archive":
        try:
            settings = Settings()
        except ValueError as error:
            print(
                f"voca archive: конфиг не прочитан ({config_path()}): {error}",
                file=sys.stderr,
            )
            sys.exit(2)
        archive_search(settings.session.path, args.query, args.limit)
        return
    if args.command == "models":
        try:
            settings = Settings()
        except ValueError as error:
            print(
                f"voca models: конфиг не прочитан ({config_path()}): {error}",
                file=sys.stderr,
            )
            sys.exit(2)
        sys.exit(asyncio.run(models_command(settings, args)))
    if args.command == "bench":
        try:
            settings = Settings()
        except ValueError as error:
            print(
                f"voca bench: конфиг не прочитан ({config_path()}): {error}",
                file=sys.stderr,
            )
            sys.exit(2)
        modes = [
            bool(args.text),
            args.recover,
            bool(args.approve),
            args.answer is not None,
            args.steer is not None,
            args.cancel,
        ]
        keyed = any(modes[2:])
        if (
            sum(modes) != 1
            or (keyed and not args.key)
            or (args.recover and args.key)
            or (args.agent and not args.text)
        ):
            print(
                "voca bench delegate: нужен текст, --recover или --approve, --answer, "
                "--steer, --cancel с --key",
                file=sys.stderr,
            )
            sys.exit(2)
        if not settings.delegation_agents():
            print(
                "voca bench: VOCA_HERMES_URL и VOCA_HERMES_KEY не заданы "
                "или нет [[delegation.agents]] (set -a; . ./.env; set +a)",
                file=sys.stderr,
            )
            sys.exit(2)
        try:
            code = asyncio.run(bench_delegate(settings, args))
        except KeyboardInterrupt:
            print(
                "voca bench: прервано; довести задачи — voca bench delegate --recover",
                file=sys.stderr,
            )
            sys.exit(130)
        sys.exit(code)
    settings = Settings()
    try:
        app = create_app(settings, default_dist_dir())
    except FileNotFoundError as error:
        print(f"voca web: {error}", file=sys.stderr)
        sys.exit(2)
    web.run_app(app, host=settings.web_host, port=settings.web_port)


if __name__ == "__main__":
    main()
