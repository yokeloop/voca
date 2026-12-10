import json

LIMIT = 120
SEP = " · "
SKILL_TOOLS = frozenset({"skill_read", "skill_write"})
DAYS = {"today": "сегодня", "tomorrow": "завтра", "week": "неделя"}
MEMORY_OPS = {"add": "запись", "replace": "правка", "remove": "удаление"}
SKILL_OPS = {"update": "правка", "remove": "удаление"}
PLAIN = {
    "web_search": "Поиск в интернете",
    "memory_read": "Память · чтение",
    "list_tasks": "Поручения Hermes · список",
    "list_notifications": "Уведомления Hermes",
    "delegate": "Поручение Hermes",
    "mute_microphone": "Микрофон · выключение",
    "leave_room": "Отключение от комнаты",
}
KEYED = {
    "get_time": ("Время", ("timezone",)),
    "skill_read": ("Скилл", ("name",)),
    "mypi_task_list": ("Задачи mypi", ("project", "status")),
    "mypi_task_show": ("Задача mypi", ("key",)),
    "mypi_inbox": ("Сообщения mypi", ("to",)),
    "task_status": ("Поручение Hermes · статус", ("id",)),
    "cancel_task": ("Поручение Hermes · отмена", ("id",)),
    "steer_task": ("Поручение Hermes · уточнение", ("id",)),
    "unload_models": ("Модели · выгрузка", ("model",)),
    "load_models": ("Модели · загрузка", ("model",)),
}


def is_skill(name: str) -> bool:
    return name in SKILL_TOOLS


def args_of(arguments: str) -> dict[str, object]:
    try:
        args = json.loads(arguments)
    except ValueError:
        return {}
    return args if isinstance(args, dict) else {}


def value(args: dict[str, object], key: str) -> str | None:
    v = args.get(key)
    if not isinstance(v, str) or not v.strip():
        return None
    return " ".join(v.split())


def clip(text: str) -> str:
    text = " ".join(text.split())
    if len(text) > LIMIT:
        return text[: LIMIT - 1].rstrip() + "…"
    return text


def parts(name: str, args: dict[str, object]) -> list[str | None]:
    if name in PLAIN:
        return [PLAIN[name]]
    if name in KEYED:
        label, keys = KEYED[name]
        return [label, *(value(args, key) for key in keys)]
    if name == "get_weather":
        return ["Погода", value(args, "city"), DAYS.get(value(args, "day") or "")]
    if name == "memory_write":
        return ["Память", MEMORY_OPS.get(value(args, "op") or "")]
    if name == "skill_write":
        op = value(args, "op")
        if op == "create":
            return ["Скилл агента", "создание"]
        if op in SKILL_OPS:
            target = value(args, "name")
            return [
                "Скилл агента",
                SKILL_OPS[op] if target is None else f"{SKILL_OPS[op]} {target}",
            ]
        return ["Скилл агента"]
    return [name]


def tool_line(name: str, arguments: str) -> str:
    return clip(SEP.join(p for p in parts(name, args_of(arguments)) if p))


def tool_item(
    call_id: str, name: str, arguments: str, status: str, at: float
) -> dict[str, object]:
    return {
        "call_id": call_id,
        "name": name,
        "text": tool_line(name, arguments),
        "skill": is_skill(name),
        "status": status,
        "at": at,
    }
