import ast
from datetime import datetime
from pathlib import Path

import pytest
from livekit.agents import ToolError

from voca.tools.clock import ZONE_UNKNOWN, now_in, time_view

CLOCK = Path(__file__).resolve().parents[1] / "src" / "voca" / "tools" / "clock.py"


def test_time_view_russian() -> None:
    assert time_view(datetime(2026, 12, 2, 14, 35), "Asia/Tokyo") == {
        "timezone": "Asia/Tokyo",
        "time": "14:35",
        "date": "среда, 2 декабря 2026",
    }


def test_now_in_zone() -> None:
    assert now_in("Asia/Tokyo")["timezone"] == "Asia/Tokyo"
    assert now_in(" Asia/Tokyo ")["timezone"] == "Asia/Tokyo"
    assert now_in(None)["timezone"] == "local"
    assert now_in("")["timezone"] == "local"


def test_unknown_zone() -> None:
    for name in ("Tokyo", "../etc", "asia/tokyo"):
        with pytest.raises(ToolError) as error:
            now_in(name)
        assert error.value.message == ZONE_UNKNOWN


def test_no_network_import() -> None:
    names: set[str] = set()
    for node in ast.walk(ast.parse(CLOCK.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    assert "httpx" not in names
