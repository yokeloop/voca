from voca.speech.ids import cut_ids, finish_ids


def run(parts: list[str]) -> str:
    buffer = ""
    out: list[str] = []
    for part in parts:
        text, buffer = cut_ids(buffer + part)
        out.append(text)
    out.append(finish_ids(buffer))
    return "".join(out)


def test_plain_speech_unchanged() -> None:
    assert run(["Поручил Hermes. Сообщу результат."]) == (
        "Поручил Hermes. Сообщу результат."
    )


def test_decimal_point_is_not_a_boundary() -> None:
    assert cut_ids("Версия 3.5 вышла") == ("", "Версия 3.5 вышла")


def test_boundary_keeps_spaces_and_tail() -> None:
    assert cut_ids("Готово!!  Запрос одобрен… Дальше") == (
        "Готово!!  Запрос одобрен… ",
        "Дальше",
    )


def test_tail_without_point_is_finished() -> None:
    assert finish_ids("Сообщу результат") == "Сообщу результат"
    assert finish_ids("") == ""


def test_call_ids_are_cut() -> None:
    assert run(["Задача call_c13 готова. Поручение call_", "c15a в работе"]) == (
        "Задача готова. Поручение в работе"
    )


def test_claims_are_not_cut() -> None:
    assert run(["Передал агенту. Запомнил."]) == "Передал агенту. Запомнил."
