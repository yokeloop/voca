import logging
from pathlib import Path

import httpx
import pytest
from livekit.agents import llm

from voca.app.wiring import make_tools
from voca.config import Settings, ToolsConfig
from voca.conversation.skills import SkillLimits
from voca.tools.build import own_tools, read_secret
from voca.tools.memory import MemoryTool
from voca.tools.mypi import Mypi
from voca.tools.search import Search
from voca.tools.skills import SkillsTool
from voca.tools.turn import Turns
from voca.tools.weather import Weather

TIME = ["get_time", "memory_read", "memory_write", "skill_read"]
ALL = [
    *TIME,
    "get_weather",
    "web_search",
    "mypi_task_list",
    "mypi_task_show",
    "mypi_inbox",
]


def names(tools: list[llm.Tool]) -> list[str]:
    return [tool.id for tool in tools if isinstance(tool, llm.FunctionTool)]


def test_own_tools_order_and_schema(tmp_path: Path) -> None:
    client = httpx.AsyncClient()
    tools = own_tools(
        Turns(),
        weather=Weather(client, ""),
        search=Search(client, 8.0),
        mypi=Mypi(client, ""),
        memory=MemoryTool(tmp_path / "memory.md", 2200),
        skills=SkillsTool(tmp_path / "skills", SkillLimits()),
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
    write = schemas["memory_write"]
    assert write["required"] == ["op"]
    assert write["properties"]["op"]["enum"] == ["add", "replace", "remove"]
    assert write["properties"]["section"]["enum"] == ["user", "notes"]
    assert schemas["memory_read"]["properties"] == {}
    assert schemas["skill_read"]["required"] == ["name"]


def test_own_tools_time_only(tmp_path: Path) -> None:
    tools = own_tools(
        Turns(),
        weather=None,
        search=None,
        mypi=None,
        memory=MemoryTool(tmp_path / "memory.md", 2200),
        skills=SkillsTool(tmp_path / "skills", SkillLimits()),
    )
    assert names(tools) == TIME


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


def test_make_tools_without_section() -> None:
    assert names(make_tools(Settings(), Turns())) == TIME


def test_make_tools_section_enables_weather() -> None:
    settings = Settings(tools=ToolsConfig())
    assert names(make_tools(settings, Turns())) == [*TIME, "get_weather"]


def test_make_tools_all(tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_text("k-secret\n", encoding="utf-8")
    token = tmp_path / "token"
    token.write_text("t-secret\n", encoding="utf-8")
    settings = Settings(
        tools=ToolsConfig(
            firecrawl_key_file=key,
            mypi_url="http://mypi.example:8737/",
            mypi_token_file=token,
        )
    )
    assert names(make_tools(settings, Turns())) == ALL


def test_make_tools_missing_key_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    token = tmp_path / "token"
    token.write_text("t-secret\n", encoding="utf-8")
    missing = tmp_path / "missing-key"
    settings = Settings(
        tools=ToolsConfig(
            firecrawl_key_file=missing,
            mypi_url="http://mypi.example:8737",
            mypi_token_file=token,
        )
    )
    with caplog.at_level(logging.WARNING, logger="voca.tools"):
        found = names(make_tools(settings, Turns()))
    assert "web_search" not in found
    assert "mypi_inbox" in found
    assert str(missing) in caplog.text
    assert "t-secret" not in caplog.text


def test_make_tools_mypi_needs_both(caplog: pytest.LogCaptureFixture) -> None:
    settings = Settings(tools=ToolsConfig(mypi_url="http://mypi.example:8737"))
    with caplog.at_level(logging.WARNING, logger="voca.tools"):
        found = names(make_tools(settings, Turns()))
    assert not any(name.startswith("mypi_") for name in found)
    assert "mypi_url and mypi_token_file are both needed" in caplog.text
