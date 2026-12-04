from pathlib import Path

import httpx
from livekit.agents import llm

from voca.tools.build import own_tools, read_secret
from voca.tools.mypi import Mypi
from voca.tools.search import Search
from voca.tools.turn import Turns
from voca.tools.weather import Weather

ALL = [
    "get_time",
    "get_weather",
    "web_search",
    "mypi_task_list",
    "mypi_task_show",
    "mypi_inbox",
]


def names(tools: list[llm.Tool]) -> list[str]:
    return [tool.id for tool in tools if isinstance(tool, llm.FunctionTool)]


def test_own_tools_order_and_schema() -> None:
    client = httpx.AsyncClient()
    tools = own_tools(
        Turns(),
        weather=Weather(client, ""),
        search=Search(client, 8.0),
        mypi=Mypi(client, ""),
    )
    assert names(tools) == ALL
    schemas = {
        tool.id: llm.utils.build_legacy_openai_schema(tool)["function"]["parameters"]
        for tool in tools
        if isinstance(tool, llm.FunctionTool)
    }
    for schema in schemas.values():
        assert "context" not in schema["properties"]
    weather = schemas["get_weather"]
    assert "city" not in weather.get("required", [])
    assert weather["properties"]["day"]["enum"] == ["today", "tomorrow", "week"]
    assert schemas["web_search"]["required"] == ["query"]
    assert schemas["mypi_task_show"]["required"] == ["key"]


def test_own_tools_time_only() -> None:
    tools = own_tools(Turns(), weather=None, search=None, mypi=None)
    assert names(tools) == ["get_time"]


def test_read_secret(tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_text("k-secret\n", encoding="utf-8")
    assert read_secret(key) == "k-secret"
    link = tmp_path / "link"
    link.symlink_to(key)
    assert read_secret(link) == "k-secret"
    assert read_secret(tmp_path / "missing") is None
    empty = tmp_path / "empty"
    empty.write_text("\n", encoding="utf-8")
    assert read_secret(empty) is None
