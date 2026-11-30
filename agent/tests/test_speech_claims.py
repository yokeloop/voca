from voca.speech.claims import claim, cut_claims, finish_claims


def run(parts: list[str]) -> tuple[str, list[str]]:
    buffer = ""
    out: list[str] = []
    cut: list[str] = []
    for part in parts:
        text, buffer, found = cut_claims(buffer + part)
        out.append(text)
        cut.extend(found)
    text, found = finish_claims(buffer)
    out.append(text)
    cut.extend(found)
    return "".join(out), cut


def test_claim_sentence_is_cut() -> None:
    text, cut = run(
        ["Запрос на скрипт отправлен на рассмотрение. О результате сообщит агент."]
    )
    assert text == "О результате сообщит агент."
    assert cut == ["Запрос на скрипт отправлен на рассмотрение."]


def test_claim_words() -> None:
    assert claim("Запрос разрешён.")
    assert claim("ЗАПРОС ОТКЛОНЁН!")
    assert not claim("Поручил Hermes.")
    assert not claim("Разрешил удалить каталог.")


def test_plain_speech_unchanged() -> None:
    text, cut = run(["Поручил Hermes. Сообщу результат."])
    assert text == "Поручил Hermes. Сообщу результат."
    assert cut == []


def test_resolved_claim_cut() -> None:
    assert run(["Запрос разрешён."]) == ("", ["Запрос разрешён."])


def test_decimal_point_is_not_a_boundary() -> None:
    text, buffer, cut = cut_claims("Версия 3.5 вышла")
    assert (text, buffer, cut) == ("", "Версия 3.5 вышла", [])


def test_boundary_keeps_spaces_and_tail() -> None:
    text, buffer, cut = cut_claims("Готово!!  Запрос одобрен… Дальше")
    assert text == "Готово!!  "
    assert buffer == "Дальше"
    assert cut == ["Запрос одобрен…"]


def test_tail_without_point_is_finished() -> None:
    assert finish_claims("Запрос подтверждён") == ("", ["Запрос подтверждён"])
    assert finish_claims("Сообщу результат") == ("Сообщу результат", [])
    assert finish_claims("") == ("", [])


def test_call_ids_are_cut() -> None:
    text, cut = run(["Задача call_c13 готова. Поручение call_", "c15a в работе"])
    assert text == "Задача готова. Поручение в работе"
    assert cut == []
