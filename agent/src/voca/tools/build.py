from pathlib import Path
from typing import Any, Literal

from livekit.agents import RunContext, function_tool, llm

from voca.tools.clock import now_in
from voca.tools.memory import MemoryTool
from voca.tools.mypi import Mypi
from voca.tools.search import Search
from voca.tools.skills import SkillsTool
from voca.tools.turn import Turns
from voca.tools.weather import Weather

TIME_DESCRIPTION = "Текущие время, дата и день недели; timezone — часовой пояс IANA, например Asia/Tokyo или America/New_York, если спрашивают о другом месте, без него — местное время."
WEATHER_DESCRIPTION = "Погода на сегодня, завтра или неделю (day: today, tomorrow, week); city — официальное название города в именительном падеже, например Москва или Санкт-Петербург."
SEARCH_DESCRIPTION = "Поиск в интернете только для свежих данных: новости, курсы, расписания, недавние события; глубокое исследование поручай через delegate."
TASK_LIST_DESCRIPTION = "Задачи проектов mypi с ключами вида VOCA-12, не поручения Hermes: project — код проекта латиницей заглавными (VOCA, MP), даже если он назван по-русски, status — new, research, planning, in_progress, review, blocked, paused, merged, done; без status — только незавершённые."
TASK_SHOW_DESCRIPTION = "Одна задача mypi по ключу, например VOCA-63: название, статус, проект, родитель, когда обновлена."
MEMORY_READ_DESCRIPTION = "Память о пользователе: все пункты с id, разделом (user — о пользователе, notes — заметки) и текстом, сколько символов занято и предел. Вызывай, когда спрашивают, что ты помнишь, просят проверить, записалось ли, и перед replace или remove: id меняются после каждой записи."
MEMORY_WRITE_DESCRIPTION = "Изменить память о пользователе сразу: op add — новый пункт text в раздел section (user — факты о пользователе, notes — прочее); replace — заменить текст пункта id; remove — удалить пункт id. id бери из последнего ответа memory_read или memory_write. Пиши коротко, в третьем лице, например «Живёт в Нови-Саде». Пароли, ключи, токены и номера карт не записывай."
SKILL_READ_DESCRIPTION = "Тело скилла name из перечня скиллов в инструкциях: короткая инструкция, как выполнить просьбу имеющимися инструментами. Загрузи, когда просьба подходит под описание скилла или пользователь назвал скилл, затем действуй по телу. Чтобы перечислить скиллы, не вызывай: перескажи перечень."
INBOX_DESCRIPTION = "Непрочитанные сообщения mypi для получателя to: global, организация, код проекта или ключ задачи; без to — получатель из настроек; limit — сколько показать, до 20."


def own_tools(
    turns: Turns,
    *,
    weather: Weather | None,
    search: Search | None,
    mypi: Mypi | None,
    memory: MemoryTool,
    skills: SkillsTool,
) -> list[llm.Tool]:
    async def get_time(context: RunContext[Any], timezone: str | None = None) -> str:
        async def call() -> dict[str, Any]:
            return now_in(timezone)

        return await turns.run(
            context, "get_time", "time", {"timezone": timezone}, call
        )

    async def memory_read(context: RunContext[Any]) -> str:
        async def call() -> dict[str, Any]:
            return memory.read()

        return await turns.run(context, "memory_read", "memory", {}, call)

    async def memory_write(
        context: RunContext[Any],
        op: Literal["add", "replace", "remove"],
        text: str | None = None,
        section: Literal["user", "notes"] = "user",
        id: int | None = None,
    ) -> str:
        async def call() -> dict[str, Any]:
            return memory.write(op, text, section, id)

        return await turns.run(
            context,
            "memory_write",
            "memory_write",
            {"op": op, "text": text, "section": section, "id": id},
            call,
        )

    async def skill_read(context: RunContext[Any], name: str) -> str:
        async def call() -> dict[str, Any]:
            return skills.read(name)

        return await turns.run(context, "skill_read", "skill", {"name": name}, call)

    tools: list[llm.Tool] = [
        function_tool(get_time, name="get_time", description=TIME_DESCRIPTION),
        function_tool(
            memory_read, name="memory_read", description=MEMORY_READ_DESCRIPTION
        ),
        function_tool(
            memory_write, name="memory_write", description=MEMORY_WRITE_DESCRIPTION
        ),
        function_tool(
            skill_read, name="skill_read", description=SKILL_READ_DESCRIPTION
        ),
    ]
    if weather is not None:
        forecast = weather

        async def get_weather(
            context: RunContext[Any],
            city: str | None = None,
            day: Literal["today", "tomorrow", "week"] = "today",
        ) -> str:
            return await turns.run(
                context,
                "get_weather",
                "weather",
                {"city": city, "day": day},
                lambda: forecast.forecast(city, day),
            )

        tools.append(
            function_tool(
                get_weather, name="get_weather", description=WEATHER_DESCRIPTION
            )
        )
    if search is not None:
        finder = search

        async def web_search(context: RunContext[Any], query: str) -> str:
            return await turns.run(
                context,
                "web_search",
                "search",
                {"query": query},
                lambda: finder.search(query),
            )

        tools.append(
            function_tool(web_search, name="web_search", description=SEARCH_DESCRIPTION)
        )
    if mypi is not None:
        source = mypi

        async def mypi_task_list(
            context: RunContext[Any],
            project: str | None = None,
            status: str | None = None,
        ) -> str:
            return await turns.run(
                context,
                "mypi_task_list",
                "mypi",
                {"project": project, "status": status},
                lambda: source.task_list(project, status),
            )

        async def mypi_task_show(context: RunContext[Any], key: str) -> str:
            return await turns.run(
                context,
                "mypi_task_show",
                "mypi",
                {"key": key},
                lambda: source.task_show(key),
            )

        async def mypi_inbox(
            context: RunContext[Any], to: str | None = None, limit: int | None = None
        ) -> str:
            return await turns.run(
                context,
                "mypi_inbox",
                "mypi",
                {"to": to, "limit": limit},
                lambda: source.inbox(to, limit),
            )

        tools += [
            function_tool(
                mypi_task_list, name="mypi_task_list", description=TASK_LIST_DESCRIPTION
            ),
            function_tool(
                mypi_task_show, name="mypi_task_show", description=TASK_SHOW_DESCRIPTION
            ),
            function_tool(mypi_inbox, name="mypi_inbox", description=INBOX_DESCRIPTION),
        ]
    return tools


def read_secret(path: Path) -> str | None:
    try:
        text = path.expanduser().read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text or None
