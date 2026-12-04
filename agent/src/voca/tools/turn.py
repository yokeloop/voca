import json
import random
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from livekit.agents import RunContext, ToolError
from livekit.agents.voice import AgentSession

from voca.conversation.route import FILLERS, RECENT_FILLERS, pick_fresh

Voice = Callable[[AgentSession[Any], str, str], None]


class Turns:
    def __init__(self, choose: Callable[[Sequence[str]], str] = random.choice) -> None:
        self.voice: Voice | None = None
        self.choose = choose
        self.turn: str | None = None
        self.cache: dict[tuple[str, str], dict[str, Any] | str] = {}
        self.filled = False
        self.recent: deque[str] = deque(maxlen=RECENT_FILLERS)

    async def run(
        self,
        context: RunContext[Any],
        name: str,
        kind: str,
        args: dict[str, Any],
        call: Callable[[], Awaitable[dict[str, Any]]],
    ) -> str:
        handle = context.speech_handle.id
        if handle != self.turn:
            self.turn = handle
            self.cache.clear()
            self.filled = False
        key = (
            name,
            json.dumps(
                {k: v for k, v in args.items() if v is not None},
                sort_keys=True,
                ensure_ascii=False,
            ),
        )
        if name != "memory_write" and key in self.cache:
            cached = self.cache[key]
            if isinstance(cached, str):
                raise ToolError(cached)
            return json.dumps({**cached, "repeated": True}, ensure_ascii=False)
        if not self.filled:
            self.filled = True
            phrase = pick_fresh(FILLERS[kind], list(self.recent), self.choose)
            self.recent.append(phrase)
            if self.voice is not None:
                self.voice(context.session, name, phrase)
        try:
            result = await call()
        except ToolError as error:
            if name != "memory_write":
                self.cache[key] = error.message
            raise
        if name == "memory_write":
            for stale in [k for k in self.cache if k[0] == "memory_read"]:
                del self.cache[stale]
        else:
            self.cache[key] = result
        return json.dumps(result, ensure_ascii=False)
