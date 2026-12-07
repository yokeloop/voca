import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal, Protocol, cast

Kind = Literal["noise", "reply"]
KINDS: tuple[Kind, ...] = ("noise", "reply")
Move = Literal["approve", "deny", "next", "repeat", "ask", "exit", "other"]
MOVES: tuple[Move, ...] = ("approve", "deny", "next", "repeat", "ask", "exit", "other")
Read = Literal["read", "other"]
READS: tuple[Read, ...] = ("read", "other")
Route = Literal["work", "quick", "talk", "steer", "end"]
ROUTES: tuple[Route, ...] = ("work", "quick", "talk", "steer", "end")
Answer = Literal["answer", "ask", "other"]
ANSWERS: tuple[Answer, ...] = ("answer", "ask", "other")
Call = Literal["call", "other"]
CALLS: tuple[Call, ...] = ("call", "other")
Ask = Literal["plain", "read", "stream", "route", "answer"]


@dataclass(frozen=True)
class DecisionFailure:
    reason: str
    ms: int


@dataclass(frozen=True)
class SorterPrompt:
    instructions: str
    criteria: dict[str, str]
    keep_words: frozenset[str]
    max_words: int
    min_words: int
    read_instructions: str
    read_criteria: dict[str, str]
    stream_instructions: str
    stream_criteria: dict[str, str]
    route_instructions: str
    route_criteria: dict[str, str]
    answer_instructions: str
    answer_criteria: dict[str, str]
    call_instructions: str
    call_criteria: dict[str, str]


@dataclass(frozen=True)
class Sorted:
    kind: Kind | None
    confidence: float
    ms: int
    read: Read | None = None
    read_confidence: float = 0.0
    move: Move | None = None
    move_confidence: float = 0.0
    route: Route | None = None
    route_confidence: float = 0.0
    answer: Answer | None = None
    answer_confidence: float = 0.0
    call: Call | None = None
    call_confidence: float = 0.0


class Sorter(Protocol):
    async def sort(
        self, state: dict[str, str], ask: Ask = "plain", *, call: bool = False
    ) -> Sorted | DecisionFailure: ...


def _share(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not 0 <= value <= 1:
        return None
    return float(value)


def sorter_state(
    agent_last: str, phrase: str, names: Sequence[str] = ()
) -> dict[str, str]:
    state = {"последняя фраза агента": agent_last, "фраза пользователя": phrase}
    if names:
        state["имя агента"] = ", ".join(names)
    return state


def sorter_body(
    prompt: SorterPrompt,
    state: dict[str, str],
    model: str,
    ask: Ask = "plain",
    *,
    route: bool = True,
    call: bool = False,
) -> dict[str, Any]:
    if ask == "stream":
        stream = {
            "type": "choice",
            "instructions": prompt.stream_instructions,
            "criteria": {name: prompt.stream_criteria[name] for name in MOVES},
        }
        return {"model": model, "state": state, "questions": {"stream": stream}}
    if ask == "answer":
        answer = {
            "type": "choice",
            "instructions": prompt.answer_instructions,
            "criteria": {name: prompt.answer_criteria[name] for name in ANSWERS},
        }
        return {"model": model, "state": state, "questions": {"answer": answer}}
    route_question = {
        "type": "choice",
        "instructions": prompt.route_instructions,
        "criteria": {name: prompt.route_criteria[name] for name in ROUTES},
    }
    if ask == "route":
        return {"model": model, "state": state, "questions": {"route": route_question}}
    questions: dict[str, Any] = {
        "kind": {
            "type": "choice",
            "instructions": prompt.instructions,
            "criteria": {name: prompt.criteria[name] for name in KINDS},
        },
    }
    if ask == "read":
        questions["read"] = {
            "type": "choice",
            "instructions": prompt.read_instructions,
            "criteria": {name: prompt.read_criteria[name] for name in READS},
        }
    if route:
        questions["route"] = route_question
    if call:
        questions["call"] = {
            "type": "choice",
            "instructions": prompt.call_instructions,
            "criteria": {name: prompt.call_criteria[name] for name in CALLS},
        }
    return {"model": model, "state": state, "questions": questions}


def _pick(
    answers: dict[str, Any], name: str, names: tuple[str, ...]
) -> tuple[str, float] | None:
    answer = answers.get(name)
    if not isinstance(answer, dict):
        return None
    picked = answer.get("choice")
    confidence = _share(answer.get("confidence"))
    if confidence is None or picked not in names:
        return None
    return picked, confidence


def read_sort(
    data: object, ms: int, ask: Ask = "plain", *, call: bool = False
) -> Sorted | DecisionFailure:
    failure = DecisionFailure("bad_answer", ms)
    answers = data.get("answers") if isinstance(data, dict) else None
    if not isinstance(answers, dict):
        return failure
    if ask == "stream":
        move = _pick(answers, "stream", MOVES)
        if move is None:
            return failure
        return Sorted(None, 0.0, ms, move=cast(Move, move[0]), move_confidence=move[1])
    if ask == "route":
        route = _pick(answers, "route", ROUTES)
        if route is None:
            return failure
        return Sorted(
            None, 0.0, ms, route=cast(Route, route[0]), route_confidence=route[1]
        )
    if ask == "answer":
        answer = _pick(answers, "answer", ANSWERS)
        if answer is None:
            return failure
        return Sorted(
            None, 0.0, ms, answer=cast(Answer, answer[0]), answer_confidence=answer[1]
        )
    kind = _pick(answers, "kind", KINDS)
    if kind is None:
        return failure
    result = Sorted(cast(Kind, kind[0]), kind[1], ms)
    if ask == "read":
        read = _pick(answers, "read", READS)
        if read is None:
            return failure
        result = replace(result, read=cast(Read, read[0]), read_confidence=read[1])
    if call:
        picked = _pick(answers, "call", CALLS)
        if picked is None:
            return failure
        result = replace(result, call=cast(Call, picked[0]), call_confidence=picked[1])
    route = _pick(answers, "route", ROUTES)
    if route is not None:
        result = replace(result, route=cast(Route, route[0]), route_confidence=route[1])
    return result


def words(text: str) -> list[str]:
    return re.findall(r"\w+(?:-\w+)*", text.lower().replace("ё", "е"))


def _near(word: str, name: str) -> bool:
    if len(word) == len(name):
        return sum(a != b for a, b in zip(word, name, strict=True)) <= 1
    short, long = sorted((word, name), key=len)
    if len(long) - len(short) != 1:
        return False
    return any(long[:i] + long[i + 1 :] == short for i in range(len(long)))


def named(word: str, names: Collection[str]) -> bool:
    return any(word == name or (len(name) >= 4 and _near(word, name)) for name in names)


def drop(
    text: str,
    result: Sorted | DecisionFailure,
    prompt: SorterPrompt,
    *,
    speaking: bool,
) -> bool:
    found = words(text)
    if prompt.keep_words.intersection(found):
        return False
    if text.strip()[:1].islower():
        return False
    if isinstance(result, Sorted):
        return result.kind == "noise" and len(found) <= prompt.max_words
    return speaking and len(found) < prompt.min_words
