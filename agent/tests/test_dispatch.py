import asyncio
import math
from typing import Any, cast

import pytest
from livekit import api

from voca.app.dispatch import (
    MAX_ROUNDS,
    WINDOW_S,
    Decision,
    Member,
    Pending,
    age_seconds,
    decide,
    ensure_agent,
)

NOW = 1_800_000_000.0
USER = Member("user-phone", agent=False)
AGENT = Member("agent-AJ_1", agent=True)
STALE = Member("agent-AJ_old", agent=False)


def test_only_agent() -> None:
    assert decide([AGENT], []) == Decision("nothing")


def test_user_without_agent() -> None:
    assert decide([USER], []) == Decision("create")


def test_empty_room() -> None:
    assert decide([], []) == Decision("nothing")


def test_user_and_agent() -> None:
    assert decide([USER, AGENT], []) == Decision("nothing")


def test_user_without_agent_fresh_dispatch() -> None:
    assert decide([USER], [Pending("voca", age_s=3.0)]) == Decision("wait", 7.0)


def test_old_or_foreign_dispatch_creates() -> None:
    dispatches = [Pending("voca", age_s=12.0), Pending("other", age_s=1.0)]
    assert decide([USER], dispatches) == Decision("create")


def test_wait_uses_youngest() -> None:
    dispatches = [Pending("voca", 2.0), Pending("voca", 8.0)]
    assert decide([USER], dispatches) == Decision("wait", 8.0)


def test_age_units() -> None:
    for scale in (1, 1_000, 1_000_000_000):
        created_at = int(NOW * scale) - 5 * scale
        assert age_seconds(created_at, NOW) == pytest.approx(5.0)


def test_age_unset() -> None:
    assert age_seconds(0, NOW) == math.inf


def test_age_future() -> None:
    assert age_seconds(int(NOW) + 30, NOW) == 0.0


def participants(*members: Member) -> api.ListParticipantsResponse:
    return api.ListParticipantsResponse(
        participants=[
            api.ParticipantInfo(
                identity=member.identity,
                kind=api.ParticipantInfo.Kind.AGENT
                if member.identity.startswith("agent-")
                else api.ParticipantInfo.Kind.STANDARD,
            )
            for member in members
        ]
    )


def dispatch(age_s: float) -> api.AgentDispatch:
    return api.AgentDispatch(
        agent_name="voca",
        state=api.AgentDispatchState(created_at=int(NOW - age_s)),
    )


class FakeRoom:
    def __init__(self, answers: list[api.ListParticipantsResponse | Exception]) -> None:
        self.answers = answers
        self.calls: list[api.ListParticipantsRequest] = []

    async def list_participants(
        self, req: api.ListParticipantsRequest
    ) -> api.ListParticipantsResponse:
        self.calls.append(req)
        answer = self.answers[len(self.calls) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeDispatch:
    def __init__(self, answers: list[list[api.AgentDispatch] | Exception]) -> None:
        self.answers = answers
        self.listed: list[str] = []
        self.created: list[api.CreateAgentDispatchRequest] = []

    async def list_dispatch(self, room_name: str) -> list[api.AgentDispatch]:
        self.listed.append(room_name)
        answer = self.answers[len(self.listed) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def create_dispatch(
        self, req: api.CreateAgentDispatchRequest
    ) -> api.AgentDispatch:
        self.created.append(req)
        return api.AgentDispatch(id="AD_1", agent_name=req.agent_name, room=req.room)


class FakeLiveKit:
    def __init__(
        self,
        rooms: list[api.ListParticipantsResponse | Exception],
        dispatches: list[list[api.AgentDispatch] | Exception],
    ) -> None:
        self.room = FakeRoom(rooms)
        self.agent_dispatch = FakeDispatch(dispatches)


def ensure(
    lk: FakeLiveKit, live: frozenset[str] = frozenset({AGENT.identity})
) -> list[float]:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    asyncio.run(
        ensure_agent(cast(Any, lk), lambda: live, sleep=sleep, clock=lambda: NOW)
    )
    return slept


def test_ensure_creates() -> None:
    lk = FakeLiveKit([participants(USER)], [[]])
    assert ensure(lk) == []
    assert len(lk.agent_dispatch.created) == 1
    request = lk.agent_dispatch.created[0]
    assert request.agent_name == "voca"
    assert request.room == "voca"


def test_ensure_room_missing() -> None:
    error = api.TwirpError("not_found", "room not found", status=404)
    lk = FakeLiveKit([error], [])
    assert ensure(lk) == []
    assert lk.agent_dispatch.listed == []
    assert lk.agent_dispatch.created == []


def test_ensure_waits_then_agent_present() -> None:
    lk = FakeLiveKit(
        [participants(USER), participants(USER, AGENT)], [[dispatch(4.0)], []]
    )
    assert ensure(lk) == [6.0]
    assert lk.agent_dispatch.created == []


def test_ensure_waits_then_creates() -> None:
    lk = FakeLiveKit(
        [participants(USER), participants(USER)],
        [[dispatch(4.0)], [dispatch(14.0)]],
    )
    assert ensure(lk) == [6.0]
    assert len(lk.agent_dispatch.created) == 1


def test_ensure_gives_up_after_rounds() -> None:
    lk = FakeLiveKit(
        [participants(USER)] * MAX_ROUNDS,
        [[dispatch(1.0)] for _ in range(MAX_ROUNDS)],
    )
    slept = ensure(lk)
    assert len(lk.room.calls) == MAX_ROUNDS == 3
    assert len(slept) == 2
    assert lk.agent_dispatch.created == []


def unavailable() -> api.TwirpError:
    return api.TwirpError("unavailable", "no response from servers", status=503)


def test_ensure_stale_agent_creates() -> None:
    lk = FakeLiveKit([participants(USER, STALE)], [[dispatch(24.0)]])
    assert ensure(lk, frozenset()) == []
    assert len(lk.agent_dispatch.created) == 1


def test_ensure_live_agent_nothing() -> None:
    lk = FakeLiveKit([participants(USER, AGENT)], [[]])
    assert ensure(lk, frozenset({AGENT.identity})) == []
    assert lk.agent_dispatch.created == []


def test_ensure_retries_after_error() -> None:
    lk = FakeLiveKit([participants(USER), participants(USER)], [unavailable(), []])
    assert ensure(lk) == [WINDOW_S]
    assert len(lk.room.calls) == 2
    assert len(lk.agent_dispatch.created) == 1


def test_ensure_errors_every_round(caplog: pytest.LogCaptureFixture) -> None:
    lk = FakeLiveKit(
        [participants(USER)] * MAX_ROUNDS, [unavailable() for _ in range(MAX_ROUNDS)]
    )
    with caplog.at_level("INFO", logger="voca.dispatch"):
        assert ensure(lk) == [WINDOW_S] * (MAX_ROUNDS - 1)
    assert len(lk.room.calls) == MAX_ROUNDS
    assert lk.agent_dispatch.created == []
    failed = [r for r in caplog.records if "unavailable" in r.getMessage()]
    assert len(failed) == MAX_ROUNDS
