import asyncio
import json
import logging
from collections.abc import Sequence

from livekit import rtc
from livekit.agents import JobContext

from voca.clientio.toolcalls import is_skill, tool_line
from voca.session.model import ArchiveRow
from voca.session.store import SessionStore

TOPIC = "voca.history"
WHO = {
    "user": "вы",
    "assistant": "агент",
    "summary": "сжатие",
    "tool_call": "инструмент",
}


def item(row: ArchiveRow) -> dict[str, object]:
    if row.kind == "tool_call":
        name = row.name or ""
        return {
            "id": row.item_id,
            "at": row.at,
            "who": WHO[row.kind],
            "text": tool_line(name, row.text),
            "name": name,
            "skill": is_skill(name),
            "status": "error" if row.data.get("is_error") else "done",
        }
    return {
        "id": row.item_id,
        "at": row.at,
        "who": WHO[row.kind],
        "text": "" if row.kind == "summary" else row.text,
    }


def message(session_id: str, rows: Sequence[ArchiveRow]) -> str:
    return json.dumps(
        {
            "type": "history",
            "session_id": session_id,
            "items": [item(row) for row in rows],
        },
        ensure_ascii=False,
    )


class HistoryChannel:
    def __init__(self, store: SessionStore, session_id: str, limit: int) -> None:
        self.store = store
        self.session_id = session_id
        self.limit = limit
        self.room: rtc.Room | None = None
        self.sending: asyncio.Task[None] | None = None

    def bind(self, room: rtc.Room) -> None:
        self.room = room
        room.on(
            "participant_connected",
            lambda participant: self.send(participant.identity),
        )

    def send(self, identity: str) -> None:
        if self.room is None:
            return
        self.sending = asyncio.create_task(self._send(identity, self.sending))

    async def sent(self) -> None:
        while (current := self.sending) is not None and not current.done():
            await asyncio.wait({current})

    async def _send(self, identity: str, previous: asyncio.Task[None] | None) -> None:
        if previous is not None:
            await previous
        try:
            assert self.room is not None
            text = message(
                self.session_id, self.store.recent(self.session_id, self.limit)
            )
            await self.room.local_participant.send_text(
                text, topic=TOPIC, destination_identities=[identity]
            )
        except Exception:
            logging.getLogger("voca.history").exception("send history failed")


async def send_on_wait(
    ctx: JobContext, history: HistoryChannel
) -> rtc.RemoteParticipant:
    participant = await ctx.wait_for_participant()
    history.send(participant.identity)
    return participant
