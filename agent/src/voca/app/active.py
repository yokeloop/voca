from collections.abc import Callable
from typing import Any

from livekit import rtc

from voca.clientio.actions import BAD_REQUEST
from voca.clientio.cards import CardState
from voca.clientio.history import HistoryChannel
from voca.telemetry.jsonl import JsonlLog


class ActiveDevice:
    def __init__(
        self,
        room: rtc.Room,
        link: Callable[[str], None],
        cards: CardState,
        history: HistoryChannel,
        present: Callable[[bool], None],
        log: JsonlLog,
    ) -> None:
        self.room = room
        self.link = link
        self.cards = cards
        self.history = history
        self.present = present
        self.log = log
        self.active: str | None = None

    def is_active(self, identity: str) -> bool:
        return self.active is not None and identity == self.active

    def deny_all(self) -> None:
        self.room.local_participant.set_track_subscription_permissions(
            allow_all_participants=False, participant_permissions=[]
        )

    def _activate(self, identity: str, *, claimed: bool) -> None:
        self.active = identity
        self.link(identity)
        self.room.local_participant.set_track_subscription_permissions(
            allow_all_participants=False,
            participant_permissions=[
                rtc.ParticipantTrackPermission(
                    participant_identity=identity, allow_all=True
                )
            ],
        )
        self.cards.set_active(identity)
        self.log.device = identity.removeprefix("user-")
        if claimed:
            self.history.send(identity)
            self.cards.send_tasks(identity)
        self.present(True)

    def start(self, identity: str) -> None:
        if (
            identity.startswith("user-")
            and identity in self.room.remote_participants
            and self.active is None
        ):
            self._activate(identity, claimed=False)

    def joined(self, identity: str) -> None:
        if not identity.startswith("user-"):
            return
        if self.active is None:
            self._activate(identity, claimed=False)
        else:
            self.cards.publish()
        self.cards.send_tasks(identity)

    def left(self, identity: str) -> None:
        if identity != self.active:
            return
        self.active = None
        self.cards.set_active(None)
        self.deny_all()
        self.present(False)

    def claim(self, identity: str) -> dict[str, Any]:
        if (
            not identity.startswith("user-")
            or identity not in self.room.remote_participants
        ):
            return {"ok": False, "error": BAD_REQUEST}
        if identity == self.active:
            return {"ok": True}
        self._activate(identity, claimed=True)
        return {"ok": True}
