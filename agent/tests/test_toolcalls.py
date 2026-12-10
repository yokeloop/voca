import json

import pytest

from voca.clientio.toolcalls import is_skill, tool_item, tool_line


@pytest.mark.parametrize(
    ("name", "args", "line"),
    [
        ("get_time", {"timezone": "Asia/Tokyo"}, "Время · Asia/Tokyo"),
        (
            "get_weather",
            {"city": "Нови-Сад", "day": "today"},
            "Погода · Нови-Сад · сегодня",
        ),
        (
            "get_weather",
            {"city": "Белград", "day": "tomorrow"},
            "Погода · Белград · завтра",
        ),
        (
            "get_weather",
            {"city": "Белград", "day": "week"},
            "Погода · Белград · неделя",
        ),
        ("get_weather", {"city": "Белград", "day": "monday"}, "Погода · Белград"),
        ("web_search", {"query": "новости"}, "Поиск в интернете"),
        ("memory_read", {}, "Память · чтение"),
        ("memory_write", {"op": "add", "text": "x"}, "Память · запись"),
        ("memory_write", {"op": "replace", "id": "m1"}, "Память · правка"),
        ("memory_write", {"op": "remove", "id": "m1"}, "Память · удаление"),
        ("skill_read", {"name": "morning-brief"}, "Скилл · morning-brief"),
        ("skill_write", {"op": "create", "request": "x"}, "Скилл агента · создание"),
        (
            "skill_write",
            {"op": "update", "name": "morning-brief"},
            "Скилл агента · правка morning-brief",
        ),
        (
            "skill_write",
            {"op": "remove", "name": "morning-brief"},
            "Скилл агента · удаление morning-brief",
        ),
        ("skill_write", {"op": "other", "name": "x"}, "Скилл агента"),
        (
            "mypi_task_list",
            {"project": "VOCA", "status": "planning"},
            "Задачи mypi · VOCA · planning",
        ),
        ("mypi_task_show", {"key": "VOCA-97"}, "Задача mypi · VOCA-97"),
        ("mypi_inbox", {"to": "main"}, "Сообщения mypi · main"),
        ("list_tasks", {}, "Поручения Hermes · список"),
        ("task_status", {"id": "t1"}, "Поручение Hermes · статус · t1"),
        ("list_notifications", {}, "Уведомления Hermes"),
        ("cancel_task", {"id": "t1"}, "Поручение Hermes · отмена · t1"),
        (
            "steer_task",
            {"id": "t1", "text": "x"},
            "Поручение Hermes · уточнение · t1",
        ),
        ("delegate", {"task": "x"}, "Поручение Hermes"),
        ("unload_models", {"model": "llm"}, "Модели · выгрузка · llm"),
        ("load_models", {"model": "tts"}, "Модели · загрузка · tts"),
        ("mute_microphone", {}, "Микрофон · выключение"),
        ("leave_room", {}, "Отключение от комнаты"),
        ("custom_tool", {"a": "b"}, "custom_tool"),
    ],
)
def test_tool_line(name: str, args: dict[str, str], line: str) -> None:
    assert tool_line(name, json.dumps(args, ensure_ascii=False)) == line


def test_is_skill() -> None:
    assert is_skill("skill_read")
    assert is_skill("skill_write")
    assert not is_skill("memory_read")
    assert not is_skill("delegate")
    assert not is_skill("")


def test_clip_long_value() -> None:
    line = tool_line("mypi_task_show", json.dumps({"key": "к" * 300}))
    assert len(line) == 120
    assert line.endswith("…")


@pytest.mark.parametrize("arguments", ["{", "[]", ""])
def test_bad_arguments(arguments: str) -> None:
    assert tool_line("get_time", arguments) == "Время"
    assert tool_line("skill_read", arguments) == "Скилл"


def test_value_collapses_spaces() -> None:
    line = tool_line("skill_read", json.dumps({"name": "  morning \n brief "}))
    assert line == "Скилл · morning brief"
    assert tool_line("skill_read", json.dumps({"name": "   "})) == "Скилл"
    assert tool_line("skill_read", json.dumps({"name": 5})) == "Скилл"


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("memory_write", "text"),
        ("web_search", "query"),
        ("steer_task", "text"),
        ("skill_write", "request"),
        ("delegate", "task"),
    ],
)
def test_free_text_hidden(name: str, key: str) -> None:
    args = {"op": "add", "id": "t1", key: "секрет"}
    assert "секрет" not in tool_line(name, json.dumps(args, ensure_ascii=False))


def test_tool_item() -> None:
    item = tool_item("c1", "skill_read", '{"name": "morning-brief"}', "running", 1.5)
    assert item == {
        "call_id": "c1",
        "name": "skill_read",
        "text": "Скилл · morning-brief",
        "skill": True,
        "status": "running",
        "at": 1.5,
    }
