import asyncio
import json
from collections.abc import Callable

import httpx

from voca.config import DecisionConfig
from voca.conversation.decision import DecisionClient
from voca.conversation.verdict import (
    Ask,
    DecisionFailure,
    Sorted,
    sorter_body,
)

SORTER = DecisionConfig().sorter_prompt()
STATE = {"последняя фраза агента": "Привет.", "фраза пользователя": "Угу."}

Handler = Callable[[httpx.Request], httpx.Response]


def sort_answer(choice: str = "noise", confidence: float = 0.9) -> dict[str, object]:
    return {
        "answers": {
            "kind": {"type": "choice", "choice": choice, "confidence": confidence},
        }
    }


def sort(
    transport: httpx.AsyncBaseTransport,
    timeout_s: float = 0.3,
    ask: Ask = "plain",
    call: bool = False,
    call_timeout_s: float = 1.5,
) -> Sorted | DecisionFailure:
    async def main() -> Sorted | DecisionFailure:
        client = DecisionClient(
            httpx.AsyncClient(transport=transport, base_url="http://d"),
            model="d1-2B",
            sorter=SORTER,
            sorter_timeout_s=timeout_s,
            call_timeout_s=call_timeout_s,
        )
        try:
            return await client.sort(STATE, ask, call=call)
        finally:
            await client.aclose()

    return asyncio.run(main())


def test_sort_posts_body() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=sort_answer())

    sort(httpx.MockTransport(handler))
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/v1/systemone"
    assert json.loads(seen[0].content) == sorter_body(SORTER, STATE, "d1-2B")


def test_sort_stream_posts_question() -> None:
    seen: list[httpx.Request] = []
    data = {"answers": {"stream": {"choice": "approve", "confidence": 0.8}}}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=data)

    result = sort(httpx.MockTransport(handler), ask="stream")
    body = json.loads(seen[0].content)
    assert list(body["questions"]) == ["stream"]
    assert body == sorter_body(SORTER, STATE, "d1-2B", ask="stream")
    assert isinstance(result, Sorted)
    assert (result.kind, result.move, result.move_confidence) == (
        None,
        "approve",
        0.8,
    )


def test_sort_read_posts_question() -> None:
    seen: list[httpx.Request] = []
    data = sort_answer("reply")
    answers = data["answers"]
    assert isinstance(answers, dict)
    answers["read"] = {"choice": "read", "confidence": 0.7}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=data)

    result = sort(httpx.MockTransport(handler), ask="read")
    assert list(json.loads(seen[0].content)["questions"]) == ["kind", "read", "route"]
    assert isinstance(result, Sorted)
    assert (result.read, result.read_confidence) == ("read", 0.7)


def test_sort_call_posts_question() -> None:
    seen: list[httpx.Request] = []
    data = sort_answer("reply")
    answers = data["answers"]
    assert isinstance(answers, dict)
    answers["call"] = {"choice": "call", "confidence": 0.8}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=data)

    result = sort(httpx.MockTransport(handler), call=True)
    body = json.loads(seen[0].content)
    assert body == sorter_body(SORTER, STATE, "d1-2B", call=True)
    assert list(body["questions"]) == ["kind", "route", "call"]
    assert isinstance(result, Sorted)
    assert (result.call, result.call_confidence) == ("call", 0.8)

    def bare(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=sort_answer("reply"))

    failed = sort(httpx.MockTransport(bare), call=True)
    assert isinstance(failed, DecisionFailure)
    assert failed.reason == "bad_answer"


def test_sort_ok() -> None:
    result = sort(
        httpx.MockTransport(lambda _: httpx.Response(200, json=sort_answer("reply")))
    )
    assert isinstance(result, Sorted)
    assert (result.kind, result.confidence) == ("reply", 0.9)


def test_sort_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    result = sort(httpx.MockTransport(handler))
    assert isinstance(result, DecisionFailure)
    assert result.reason == "timeout"


def test_sort_deadline() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return httpx.Response(200, json=sort_answer())

    result = sort(httpx.MockTransport(handler), timeout_s=0.05)
    assert isinstance(result, DecisionFailure)
    assert result.reason == "timeout"
    assert result.ms < 1000


def test_sort_call_deadline() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)
        return httpx.Response(200, json=data)

    data = sort_answer("reply")
    answers = data["answers"]
    assert isinstance(answers, dict)
    answers["call"] = {"choice": "call", "confidence": 0.8}
    transport = httpx.MockTransport(handler)
    waited = sort(transport, timeout_s=0.05, call=True, call_timeout_s=1.0)
    assert isinstance(waited, Sorted)
    assert waited.call == "call"
    talked = sort(transport, timeout_s=0.05, call=False, call_timeout_s=1.0)
    assert isinstance(talked, DecisionFailure)
    assert talked.reason == "timeout"
    late = sort(transport, timeout_s=1.0, call=True, call_timeout_s=0.05)
    assert isinstance(late, DecisionFailure)
    assert late.reason == "timeout"


def test_sort_disabled() -> None:
    async def main() -> list[Sorted | DecisionFailure]:
        off = DecisionClient(None, model="d1-2B", sorter=SORTER)
        bare = DecisionClient(
            httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _: httpx.Response(500)),
                base_url="http://d",
            ),
            model="d1-2B",
        )
        try:
            return [await off.sort(STATE), await bare.sort(STATE)]
        finally:
            await bare.aclose()

    assert asyncio.run(main()) == [DecisionFailure("disabled", 0)] * 2
