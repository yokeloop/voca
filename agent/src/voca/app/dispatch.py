import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Literal

from livekit import api
from livekit.agents import AgentServer

from voca.config import Settings

AGENT_NAME = "voca"
ROOM = "voca"
WINDOW_S = 10.0
MAX_ROUNDS = 3
log = logging.getLogger("voca.dispatch")


@dataclass(frozen=True)
class Member:
    identity: str
    agent: bool


@dataclass(frozen=True)
class Pending:
    agent_name: str
    age_s: float


@dataclass(frozen=True)
class Decision:
    action: Literal["create", "wait", "nothing"]
    wait_s: float = 0.0


def decide(
    members: Sequence[Member], dispatches: Sequence[Pending], window: float = WINDOW_S
) -> Decision:
    users = any(m.identity.startswith("user-") for m in members)
    if not users or any(m.agent for m in members):
        return Decision("nothing")
    fresh = [
        d.age_s for d in dispatches if d.agent_name == AGENT_NAME and d.age_s < window
    ]
    if fresh:
        return Decision("wait", window - min(fresh))
    return Decision("create")


def age_seconds(created_at: int, now: float) -> float:
    if created_at == 0:
        return math.inf
    if created_at >= 1e17:
        created_at_s = created_at / 1e9
    elif created_at >= 1e14:
        created_at_s = created_at / 1e6
    elif created_at >= 1e11:
        created_at_s = created_at / 1e3
    else:
        created_at_s = float(created_at)
    return max(0.0, now - created_at_s)


async def ensure_agent(
    lk: api.LiveKitAPI,
    live: Callable[[], Collection[str]],
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.time,
) -> None:
    for round_no in range(1, MAX_ROUNDS + 1):
        try:
            response = await lk.room.list_participants(
                api.ListParticipantsRequest(room=ROOM)
            )
            listed = await lk.agent_dispatch.list_dispatch(ROOM)
        except api.TwirpError as error:
            if error.code == "not_found":
                log.info("dispatch check: room %s absent", ROOM)
                return
            log.warning("dispatch check: round=%d failed: %s", round_no, error)
            if round_no == MAX_ROUNDS:
                return
            await sleep(WINDOW_S)
            continue
        alive = live()
        members = [
            Member(
                p.identity,
                p.kind == api.ParticipantInfo.Kind.AGENT and p.identity in alive,
            )
            for p in response.participants
        ]
        now = clock()
        pending = [
            Pending(d.agent_name, age_seconds(d.state.created_at, now)) for d in listed
        ]
        decision = decide(members, pending)
        log.info(
            "dispatch check: round=%d users=%s agent=%s dispatches=%s decision=%s "
            "wait_s=%.1f",
            round_no,
            [m.identity for m in members if m.identity.startswith("user-")],
            any(m.agent for m in members),
            [
                (d.agent_name, d.state.created_at, p.age_s)
                for d, p in zip(listed, pending, strict=True)
            ],
            decision.action,
            decision.wait_s,
        )
        if decision.action == "create":
            dispatch = await lk.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(agent_name=AGENT_NAME, room=ROOM)
            )
            log.info("dispatch created: %s", dispatch.id)
            return
        if decision.action == "nothing":
            return
        if round_no == MAX_ROUNDS:
            log.info(
                "dispatch check: fresh dispatch still pending after %d rounds, "
                "nothing created",
                MAX_ROUNDS,
            )
            return
        await sleep(decision.wait_s)


async def check_room(settings: Settings, live: Callable[[], Collection[str]]) -> None:
    try:
        async with api.LiveKitAPI(
            settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret
        ) as lk:
            await ensure_agent(lk, live)
    except Exception:
        log.exception("dispatch check failed")


def on_registered(
    settings: Settings, server: AgentServer
) -> Callable[[str, object], None]:
    tasks: set[asyncio.Task[None]] = set()

    def live() -> set[str]:
        return {job.accept_arguments.identity for job in server.active_jobs}

    def handler(worker_id: str, server_info: object) -> None:
        task = asyncio.get_running_loop().create_task(check_room(settings, live))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    return handler
