import asyncio
import json
from collections.abc import Callable

import httpx
import pytest
from livekit.agents import ToolError

from voca.tools.search import FIRECRAWL_URL, SEARCH_FAILED, Search


def search(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[Search, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = httpx.AsyncClient(
        base_url=FIRECRAWL_URL,
        headers={"Authorization": "Bearer k-secret"},
        transport=httpx.MockTransport(record),
    )
    return Search(client, 8.0), requests


def found(results: list[dict[str, str]]) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "data": {"web": results}})


def test_search_request() -> None:
    tool, requests = search(lambda _: found([]))
    assert asyncio.run(tool.search("q")) == {"results": []}
    (request,) = requests
    assert request.method == "POST"
    assert (request.url.host, request.url.path) == ("api.firecrawl.dev", "/v2/search")
    assert json.loads(request.content) == {
        "query": "q",
        "limit": 3,
        "lang": "ru",
        "timeout": 8000,
    }
    assert request.headers["Authorization"] == "Bearer k-secret"


def test_search_results_clipped() -> None:
    results = [
        {
            "title": f"**Заголовок {n}** " + "длинный " * 20,
            "url": f"https://example.org/{n}",
            "description": "[Ссылка](https://x.example) _важно_ " + "слово " * 60,
        }
        for n in range(4)
    ]
    tool, _ = search(lambda _: found(results))
    output = asyncio.run(tool.search("q"))["results"]
    assert len(output) == 3
    for item in output:
        assert len(item["title"]) <= 80
        assert len(item["description"]) <= 200
        assert "**" not in item["title"]
        assert "](" not in item["description"]
        assert item["description"].startswith("Ссылка важно")
    assert output[0]["url"] == "https://example.org/0"


def test_search_failed_without_key_leak(caplog: pytest.LogCaptureFixture) -> None:
    tool, _ = search(
        lambda _: httpx.Response(
            401, json={"success": False, "error": "bad key k-secret"}
        )
    )
    with pytest.raises(ToolError) as error:
        asyncio.run(tool.search("q"))
    assert error.value.message == SEARCH_FAILED
    assert "k-secret" not in str(error.value)
    assert "k-secret" not in caplog.text
