import re
from typing import Any

import httpx
from livekit.agents import ToolError

from voca.conversation.agent import clip

FIRECRAWL_URL = "https://api.firecrawl.dev"
SEARCH_FAILED = "Поиск сейчас недоступен"
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
QUOTED = re.compile(r"^\s*>+", re.MULTILINE)
MARKS = re.compile(r"[*_#`]")


def plain(text: str) -> str:
    text = LINK.sub(r"\1", text)
    text = QUOTED.sub("", text)
    text = MARKS.sub("", text)
    return " ".join(text.split())


class Search:
    def __init__(self, client: httpx.AsyncClient, timeout_s: float) -> None:
        self.client = client
        self.timeout_s = timeout_s

    async def search(self, query: str) -> dict[str, Any]:
        body = {
            "query": query,
            "limit": 3,
            "lang": "ru",
            "timeout": int(self.timeout_s * 1000),
        }
        try:
            response = await self.client.post("/v2/search", json=body)
            if response.status_code != 200:
                raise ValueError(response.status_code)
            data = response.json()
            if data.get("success") is not True:
                raise ValueError("success")
            results = [
                {
                    "title": clip(plain(found.get("title") or ""), 80),
                    "url": found["url"],
                    "description": clip(plain(found.get("description") or ""), 200),
                }
                for found in data["data"]["web"][:3]
            ]
        except (
            httpx.HTTPError,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
            AttributeError,
        ) as error:
            raise ToolError(SEARCH_FAILED) from error
        return {"results": results}
