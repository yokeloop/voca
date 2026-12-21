"""VOCA-99: the public training set of the GGUF probe, one tool call per dialog.

uv run --project agent python bench/gguf_train/make_data.py [--full]
"""

import argparse
import asyncio
import functools
import json
import sys
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent_ru
import llm_template
from llm_common import SYSTEM_RU

OUT = Path(__file__).resolve().parent / "data" / "train.jsonl"
OUT_FULL = OUT.with_name("train_full.jsonl")
FULL = ["w1", "s1", "d1", "p7", "k1"]

SAMPLES: list[dict[str, Any]] = [
    {
        "id": "w1",
        "arguments": {"city": "Берлин", "day": "today"},
        "answer": "В Берлине сейчас облачно, плюс семь, ветер четыре метра в секунду.",
    },
    {
        "id": "w2",
        "arguments": {"city": "Москва", "day": "tomorrow"},
        "answer": "Да, возьмите зонт: завтра в Москве дождь, вероятность осадков "
        "восемьдесят процентов.",
    },
    {
        "id": "w4",
        "arguments": {"city": "Казань", "day": "week"},
        "answer": "В Казани всю неделю облачно, днём до плюс семи, ночью около плюс "
        "двух, осадки маловероятны.",
    },
    {
        "id": "t1",
        "arguments": {"timezone": "Asia/Tokyo"},
        "answer": "В Токио сейчас четырнадцать тридцать пять.",
    },
    {
        "id": "t2",
        "arguments": {"timezone": "America/New_York"},
        "answer": "В Нью-Йорке сейчас четырнадцать тридцать пять, среда, второе "
        "декабря.",
    },
    {
        "id": "s1",
        "arguments": {"query": "победитель последнего чемпионата мира по футболу"},
        "answer": "Последний чемпионат мира по футболу выиграла сборная Аргентины.",
    },
    {
        "id": "s2",
        "arguments": {"query": "курс биткоина сейчас"},
        "answer": "Биткоин сейчас торгуется около девяноста одной тысячи четырёхсот "
        "долларов.",
    },
    {
        "id": "s5",
        "arguments": {"query": "протокол MCP что это"},
        "answer": "MCP — открытый протокол, через который языковые модели подключают "
        "инструменты и данные.",
    },
    {
        "id": "d1",
        "arguments": {
            "task": "Разобраться, почему в проекте voca падают тесты, и починить их"
        },
        "answer": "Передал Hermes: он разберётся с падающими тестами в voca и "
        "починит их.",
    },
    {
        "id": "d2",
        "arguments": {
            "task": "Написать скрипт, который каждый день делает бэкап папки с "
            "фотографиями"
        },
        "answer": "Поручил Hermes написать скрипт ежедневного бэкапа папки с "
        "фотографиями.",
    },
    {
        "id": "d5",
        "arguments": {"task": "Подготовить план поездки в Грузию на неделю с бюджетом"},
        "answer": "Передал Hermes подготовить недельный план поездки в Грузию с "
        "бюджетом.",
    },
    {
        "id": "p7",
        "arguments": {"project": "VOCA", "status": None},
        "answer": "По VOCA открыты три задачи: мобильная страница с аватаром, эмоции "
        "аватара и агента и сервисы под systemd на ревью.",
    },
    {
        "id": "p8",
        "arguments": {"key": "VOCA-63"},
        "answer": "VOCA-63 — сервисы VOCA под systemd user, задача на ревью.",
    },
    {
        "id": "r1",
        "arguments": {
            "op": "add",
            "text": "Живёт в Нови-Саде",
            "section": "user",
            "id": None,
        },
        "answer": "Запомнил: вы живёте в Нови-Саде.",
    },
    {
        "id": "r2",
        "arguments": {},
        "answer": "Помню, что вас зовут Павел, вы живёте в Нови-Саде и любите "
        "короткие ответы.",
    },
    {
        "id": "k1",
        "arguments": {"name": "morning-brief"},
        "answer": "Утром у вас сводка: погода в Нови-Саде, задачи VOCA в работе и "
        "входящие mypi.",
    },
]


async def agent_tools() -> list[dict[str, Any]]:
    async with httpx.AsyncClient() as client:
        tools = agent_ru.own_schemas(client)
    llm_template.VocaAgent = functools.partial(llm_template.VocaAgent, tools=tools)
    log: dict[str, Any] = {}
    await llm_template.agent_body(log)
    schemas: list[dict[str, Any]] = log["bodies"][0]["tools"]
    return schemas


def row(
    sample: dict[str, Any],
    case: dict[str, Any],
    schemas: dict[str, dict[str, Any]],
    system: str,
    full: bool,
) -> dict[str, Any]:
    name = case["calls"][0]
    if name not in schemas:
        raise SystemExit(f"{sample['id']}: {name} нет в схемах инструментов агента")
    result = agent_ru.Mocks(case)(name, sample["arguments"])
    keys = schemas if full else [name, "delegate"]
    tools = [schemas[key] for key in dict.fromkeys(keys)]
    return {
        "id": sample["id"],
        "tools": tools,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": case["user"]},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(
                                sample["arguments"], ensure_ascii=False
                            ),
                        },
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_1",
                "content": json.dumps(result, ensure_ascii=False),
            },
            {"role": "assistant", "content": sample["answer"]},
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    system = agent_ru.loader().load().text if args.full else SYSTEM_RU
    samples = [s for s in SAMPLES if s["id"] in FULL] if args.full else SAMPLES
    out = OUT_FULL if args.full else OUT
    schemas = {tool["function"]["name"]: tool for tool in asyncio.run(agent_tools())}
    cases = {case["id"]: case for case in agent_ru.load_corpus()}
    lines = [
        json.dumps(
            row(sample, cases[sample["id"]], schemas, system, args.full),
            ensure_ascii=False,
        )
        for sample in samples
    ]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"written {out.name} {len(lines)}")


if __name__ == "__main__":
    main()
