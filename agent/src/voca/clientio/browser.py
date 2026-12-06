import json
from collections.abc import Callable
from typing import Any, Protocol

from livekit import rtc

MICROPHONE = "voca.microphone"
LEAVE = "voca.leave"
TIMEOUT_S = 5.0
NOT_LINKED = "браузер не подключён"
NO_ANSWER = "страница не ответила"
GONE = "браузер отключился"
BAD_ANSWER = "неверный ответ страницы"


class BrowserError(Exception):
    pass


class Browser(Protocol):
    def connected(self) -> bool: ...

    async def mute(self) -> None: ...

    async def leave(self) -> None: ...


class BrowserRpc:
    def __init__(
        self,
        room: rtc.Room,
        linked: Callable[[], rtc.RemoteParticipant | None],
        timeout_s: float = TIMEOUT_S,
    ) -> None:
        self.room = room
        self.linked = linked
        self.timeout_s = timeout_s

    def connected(self) -> bool:
        return self.linked() is not None

    async def _call(self, method: str, payload: dict[str, Any]) -> None:
        participant = self.linked()
        if participant is None:
            raise BrowserError(NOT_LINKED)
        try:
            text = await self.room.local_participant.perform_rpc(
                destination_identity=participant.identity,
                method=method,
                payload=json.dumps(payload),
                response_timeout=self.timeout_s,
            )
        except rtc.RpcError as error:
            if error.code in (
                rtc.RpcError.ErrorCode.RESPONSE_TIMEOUT,
                rtc.RpcError.ErrorCode.CONNECTION_TIMEOUT,
            ):
                raise BrowserError(NO_ANSWER) from None
            if error.code == rtc.RpcError.ErrorCode.RECIPIENT_DISCONNECTED:
                raise BrowserError(GONE) from None
            raise BrowserError(f"ошибка RPC {error.code}: {error.message}") from None
        try:
            answer = json.loads(text)
        except ValueError:
            raise BrowserError(BAD_ANSWER) from None
        if not isinstance(answer, dict) or not isinstance(answer.get("ok"), bool):
            raise BrowserError(BAD_ANSWER)
        if not answer["ok"]:
            reason = answer.get("error")
            if not isinstance(reason, str) or not reason:
                raise BrowserError(BAD_ANSWER)
            raise BrowserError(reason)

    async def mute(self) -> None:
        await self._call(MICROPHONE, {"enabled": False})

    async def leave(self) -> None:
        try:
            await self._call(LEAVE, {})
        except BrowserError as error:
            if str(error) != GONE:
                raise
