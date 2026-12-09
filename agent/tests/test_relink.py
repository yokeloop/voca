import asyncio
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

from livekit import rtc
from livekit.agents.voice.room_io import RoomIO, RoomOptions

from voca.app.active import ActiveDevice
from voca.clientio.cards import CardState
from voca.clientio.history import HistoryChannel
from voca.telemetry.jsonl import JsonlLog


def member(identity: str) -> Any:
    return SimpleNamespace(
        identity=identity,
        sid=f"PA_{identity}",
        name="",
        metadata="",
        attributes={},
        kind=rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD,
        disconnect_reason=None,
    )


def make() -> tuple[RoomIO, Any]:
    permissions: list[dict[str, Any]] = []
    room = SimpleNamespace(
        remote_participants={},
        local_participant=SimpleNamespace(
            identity="agent",
            permissions=permissions,
            set_track_subscription_permissions=lambda **kwargs: permissions.append(
                kwargs
            ),
        ),
        name="voca",
    )
    io = RoomIO(
        MagicMock(),
        cast(rtc.Room, room),
        options=RoomOptions(close_on_disconnect=False),
    )
    return io, room


def join(io: RoomIO, room: Any, participant: Any) -> None:
    room.remote_participants[participant.identity] = participant
    io._on_participant_connected(participant)


def leave(io: RoomIO, room: Any, participant: Any) -> None:
    del room.remote_participants[participant.identity]
    io._on_participant_disconnected(participant)


def linked(io: RoomIO) -> str | None:
    participant = io.linked_participant
    return None if participant is None else participant.identity


class Stand:
    def __init__(self) -> None:
        self.io, self.room = make()
        self.calls: list[tuple[str, Any]] = []
        self.present: list[bool] = []
        self.log = SimpleNamespace(device="")
        cards = SimpleNamespace(
            set_active=lambda identity: self.calls.append(("set_active", identity)),
            publish=lambda: self.calls.append(("publish", None)),
            send_tasks=lambda identity: self.calls.append(("send_tasks", identity)),
        )
        history = SimpleNamespace(
            send=lambda identity: self.calls.append(("history", identity)),
        )

        def present(value: bool) -> None:
            self.present.append(value)
            self.calls.append(("present", value))

        self.device = ActiveDevice(
            cast(rtc.Room, self.room),
            self.io.set_participant,
            cast(CardState, cards),
            cast(HistoryChannel, history),
            present,
            cast(JsonlLog, self.log),
        )

    def joined(self, identity: str) -> None:
        join(self.io, self.room, member(identity))
        self.device.joined(identity)

    def left(self, identity: str) -> None:
        leave(self.io, self.room, self.room.remote_participants[identity])
        self.device.left(identity)

    def permissions(self) -> list[dict[str, Any]]:
        return cast(list[dict[str, Any]], self.room.local_participant.permissions)

    def allowed(self) -> list[tuple[str, bool]]:
        last = self.permissions()[-1]
        assert last["allow_all_participants"] is False
        return [
            (p.participant_identity, p.allow_all)
            for p in last["participant_permissions"]
        ]


def test_first_user_becomes_active() -> None:
    async def main() -> None:
        stand = Stand()
        stand.joined("user-a")
        assert stand.device.active == "user-a"
        assert linked(stand.io) == "user-a"
        assert stand.allowed() == [("user-a", True)]
        assert ("set_active", "user-a") in stand.calls
        assert stand.present == [True]
        assert stand.log.device == "a"
        granted = len(stand.permissions())
        stand.calls.clear()
        stand.joined("user-b")
        assert stand.device.active == "user-a"
        assert linked(stand.io) == "user-a"
        assert ("send_tasks", "user-b") in stand.calls
        assert len(stand.permissions()) == granted
        assert stand.present == [True]

    asyncio.run(main())


def test_claim_moves_link_and_permissions() -> None:
    async def main() -> None:
        stand = Stand()
        stand.joined("user-a")
        stand.joined("user-b")
        stand.calls.clear()
        assert stand.device.claim("user-b") == {"ok": True}
        assert stand.device.active == "user-b"
        assert linked(stand.io) == "user-b"
        assert stand.allowed() == [("user-b", True)]
        assert ("set_active", "user-b") in stand.calls
        present = stand.calls.index(("present", True))
        assert stand.calls.index(("history", "user-b")) < present
        assert stand.calls.index(("send_tasks", "user-b")) < present
        assert stand.log.device == "b"

    asyncio.run(main())


def test_claim_rejects_bad_caller() -> None:
    async def main() -> None:
        stand = Stand()
        stand.joined("user-a")
        join(stand.io, stand.room, member("agent-x"))
        bad = {"ok": False, "error": "неверный запрос"}
        granted = len(stand.permissions())
        stand.calls.clear()
        assert stand.device.claim("agent-x") == bad
        assert stand.device.claim("user-ghost") == bad
        assert stand.device.claim("user-a") == {"ok": True}
        assert stand.device.active == "user-a"
        assert len(stand.permissions()) == granted
        assert stand.calls == []

    asyncio.run(main())


def test_active_leave_leaves_nobody_active() -> None:
    async def main() -> None:
        stand = Stand()
        stand.joined("user-a")
        stand.joined("user-b")
        with patch.object(
            stand.io, "set_participant", wraps=stand.io.set_participant
        ) as spy:
            stand.left("user-a")
        spy.assert_not_called()
        assert stand.device.active is None
        assert linked(stand.io) is None
        assert stand.permissions()[-1] == {
            "allow_all_participants": False,
            "participant_permissions": [],
        }
        assert stand.calls[-2:] == [("set_active", None), ("present", False)]
        assert stand.present[-1] is False

    asyncio.run(main())


def test_return_reactivates() -> None:
    async def main() -> None:
        stand = Stand()
        stand.joined("user-a")
        stand.joined("user-b")
        stand.left("user-a")
        stand.joined("user-a")
        assert stand.device.active == "user-a"
        assert linked(stand.io) == "user-a"
        assert stand.allowed() == [("user-a", True)]
        assert stand.present[-1] is True

    asyncio.run(main())


def test_new_device_while_empty_activates() -> None:
    async def main() -> None:
        stand = Stand()
        stand.joined("user-a")
        stand.joined("user-b")
        stand.left("user-a")
        assert stand.device.active is None
        stand.joined("user-c")
        assert stand.device.active == "user-c"
        assert linked(stand.io) == "user-c"
        assert stand.allowed() == [("user-c", True)]

    asyncio.run(main())


def test_inactive_leave_keeps_active() -> None:
    async def main() -> None:
        stand = Stand()
        stand.joined("user-a")
        stand.joined("user-b")
        granted = len(stand.permissions())
        stand.calls.clear()
        stand.left("user-b")
        assert stand.device.active == "user-a"
        assert linked(stand.io) == "user-a"
        assert len(stand.permissions()) == granted
        assert stand.calls == []

    asyncio.run(main())


def test_non_users_ignored() -> None:
    async def main() -> None:
        stand = Stand()
        stand.joined("user-a")
        granted = len(stand.permissions())
        stand.calls.clear()
        stand.joined("agent-x")
        stand.left("agent-x")
        assert stand.device.active == "user-a"
        assert linked(stand.io) == "user-a"
        assert len(stand.permissions()) == granted
        assert stand.calls == []

    asyncio.run(main())


def test_start_activates_first() -> None:
    async def main() -> None:
        stand = Stand()
        join(stand.io, stand.room, member("agent-x"))
        stand.device.start("agent-x")
        assert stand.device.active is None
        join(stand.io, stand.room, member("user-a"))
        stand.device.start("user-a")
        assert stand.device.active == "user-a"
        assert linked(stand.io) == "user-a"
        assert stand.allowed() == [("user-a", True)]

    asyncio.run(main())
