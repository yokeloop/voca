from voca.speech.claims import claim, cut_claims, finish_claims


def run(
    parts: list[str], confirmed: frozenset[str] = frozenset()
) -> tuple[str, list[str]]:
    buffer = ""
    out: list[str] = []
    cut: list[str] = []
    for part in parts:
        text, buffer, found = cut_claims(buffer + part, confirmed)
        out.append(text)
        cut.extend(found)
    text, found = finish_claims(buffer, confirmed)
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
    assert claim("Запрос разрешён.", frozenset())
    assert claim("ЗАПРОС ОТКЛОНЁН!", frozenset())
    assert claim("Поручил Hermes.", frozenset())
    assert not claim("Поручил Hermes.", frozenset({"delegate"}))
    assert not claim("Разрешил удалить каталог.", frozenset())


def test_plain_speech_unchanged() -> None:
    text, cut = run(["Поручил Hermes. Сообщу результат."], frozenset({"delegate"}))
    assert text == "Поручил Hermes. Сообщу результат."
    assert cut == []


def test_resolved_claim_cut() -> None:
    assert run(["Запрос разрешён."]) == ("", ["Запрос разрешён."])


def test_decimal_point_is_not_a_boundary() -> None:
    text, buffer, cut = cut_claims("Версия 3.5 вышла", frozenset())
    assert (text, buffer, cut) == ("", "Версия 3.5 вышла", [])


def test_boundary_keeps_spaces_and_tail() -> None:
    text, buffer, cut = cut_claims("Готово!!  Запрос одобрен… Дальше", frozenset())
    assert text == "Готово!!  "
    assert buffer == "Дальше"
    assert cut == ["Запрос одобрен…"]


def test_tail_without_point_is_finished() -> None:
    assert finish_claims("Запрос подтверждён", frozenset()) == (
        "",
        ["Запрос подтверждён"],
    )
    assert finish_claims("Сообщу результат", frozenset()) == ("Сообщу результат", [])
    assert finish_claims("", frozenset()) == ("", [])


def test_call_ids_are_cut() -> None:
    text, cut = run(["Задача call_c13 готова. Поручение call_", "c15a в работе"])
    assert text == "Задача готова. Поручение в работе"
    assert cut == []


def test_delegation_claim_cut_without_result() -> None:
    text, cut = run(["Передал Hermes, он уже работает. Сообщу результат."])
    assert text == "Сообщу результат."
    assert cut == ["Передал Hermes, он уже работает."]


def test_steer_confirms() -> None:
    assert run(["Передал уточнение."], frozenset({"steer_task"})) == (
        "Передал уточнение.",
        [],
    )


def test_agent_took_claim() -> None:
    assert run(["Агент взялся за работу."]) == ("", ["Агент взялся за работу."])


def test_reported_result_kept() -> None:
    for line in ("Hermes передал отчёт о коммитах.", "Агент отправил письмо."):
        assert run([line]) == (line, [])


def test_search_claim() -> None:
    line = "Нашёл в интернете, что матч в субботу."
    assert run([line]) == ("", [line])
    assert run([line], frozenset({"web_search"})) == (line, [])


def test_status_speech_kept() -> None:
    for line in ("Агент сейчас читает файлы.", "Поручение ещё идёт."):
        assert run([line]) == (line, [])


def test_memory_claim_needs_memory_tool() -> None:
    assert run(["Готово. Запомнил."]) == ("Готово. ", ["Запомнил."])
    for tool in ("memory_write", "memory_read"):
        assert run(["Готово. Запомнил."], frozenset({tool})) == (
            "Готово. Запомнил.",
            [],
        )
    assert run(["Готово. Запомнил."], frozenset({"get_time"})) == (
        "Готово. ",
        ["Запомнил."],
    )
    for sentence in ("Забыла.", "Записал.", "Сохранила.", "Удалил из памяти."):
        assert claim(sentence, frozenset()), sentence
    assert not claim("Hermes сохранил отчёт.", frozenset())


def test_memory_participle_claim_needs_memory() -> None:
    for sentence in (
        "Сохранено в памяти.",
        "Факт сохранён в память.",
        "Из памяти забыто.",
        "В памяти удалена запись.",
        "Записано в память.",
    ):
        assert claim(sentence, frozenset()), sentence
        assert not claim(sentence, frozenset({"memory_write"})), sentence
        assert not claim(sentence, frozenset({"memory_read"})), sentence
    assert not claim("Отчёт агента сохранён в памяти.", frozenset())
    assert not claim("Не забыть купить хлеб.", frozenset())
    assert not claim("Записанные данные готовы.", frozenset())


def test_true_and_foreign_sentences_kept() -> None:
    for sentence in (
        "Да, записалось: живёт в Нови-Саде.",
        "Да, сохранено, вы живёте в Нови-Саде.",
        "Вы забыли указать город.",
        "Задача удалена из списка.",
        "Освободил память.",
        "Модели выгружены, память освобождена.",
    ):
        assert not claim(sentence, frozenset()), sentence
    assert run(
        ["Да. Сохранено в памяти: живёт в Нови-Саде."], frozenset({"memory_read"})
    ) == (
        "Да. Сохранено в памяти: живёт в Нови-Саде.",
        [],
    )
