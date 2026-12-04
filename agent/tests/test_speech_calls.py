from voca.speech.calls import TextCall, finish_calls, scan_calls


def run(parts: list[str]) -> tuple[str, list[TextCall]]:
    held = ""
    out: list[str] = []
    calls: list[TextCall] = []
    for part in parts:
        text, held, found = scan_calls(held + part)
        out.append(text)
        calls.extend(found)
    out.append(finish_calls(held))
    return "".join(out), calls


def test_plain_call() -> None:
    text, calls = run(['get_weather{city:<|"|>Берлин<|"|>,day:<|"|>tomorrow<|"|>}'])
    assert text == ""
    assert calls == [TextCall("get_weather", '{"city": "Берлин", "day": "tomorrow"}')]


def test_end_marker_consumed() -> None:
    text, calls = run(
        ['get_weather{city:<|"|>Берлин<|"|>,day:<|"|>tomorrow<|"|>}<tool_call|>']
    )
    assert text == ""
    assert len(calls) == 1


def test_gemma_prefixes() -> None:
    text, calls = run(
        ['<|tool_call>call:get_time{timezone:<|"|>Asia/Tokyo<|"|>}<tool_call|>']
    )
    assert text == ""
    assert calls == [TextCall("get_time", '{"timezone": "Asia/Tokyo"}')]
    text, calls = run(["<|channel>call:get_time{}"])
    assert text == ""
    assert calls == [TextCall("get_time", "{}")]


def test_bare_values() -> None:
    _, calls = run(['mypi_inbox{to:<|"|>global<|"|>,limit:5}'])
    assert calls == [TextCall("mypi_inbox", '{"to": "global", "limit": 5}')]
    _, calls = run(["x{flag:true}"])
    assert calls == [TextCall("x", '{"flag": true}')]


def test_text_around_call_kept() -> None:
    text, calls = run(
        ['Смотрю. mypi_task_list{project:<|"|>VOCA<|"|>}\nАгент взялся за работу.']
    )
    assert text == "Смотрю. \nАгент взялся за работу."
    assert calls == [TextCall("mypi_task_list", '{"project": "VOCA"}')]


def test_split_across_chunks() -> None:
    text, calls = run(["Сейчас get_wea", 'ther{city:<|"|>Бер', 'лин<|"|>}', " Готово."])
    assert text == "Сейчас  Готово."
    assert calls == [TextCall("get_weather", '{"city": "Берлин"}')]


def test_split_prefix_markers() -> None:
    text, calls = run(["Да <|tool_c", "all>ca", "ll:get_t", "ime{}<tool_", "call|>"])
    assert text == "Да "
    assert calls == [TextCall("get_time", "{}")]


def test_broken_arguments() -> None:
    text, calls = run(["get_time{zone}"])
    assert text == ""
    assert calls == [TextCall("get_time", None)]


def test_unclosed_form_cut_at_finish() -> None:
    text, calls = run(['Сейчас get_time{timezone:<|"|>Asia'])
    assert text == "Сейчас "
    assert calls == []


def test_plain_latin_unchanged() -> None:
    for line in ("Python 3.15 выходит в октябре.", "Модель bolt-e4b отвечает."):
        assert run([line]) == (line, [])
    assert run(["Модель bolt", "-e4b отвечает."]) == ("Модель bolt-e4b отвечает.", [])


def test_stray_markers_removed() -> None:
    assert run(["Готово<tool_call|>."]) == ("Готово.", [])


KNOWN = frozenset({"web_search", "get_weather", "get_time"})


def run_known(parts: list[str]) -> tuple[str, list[TextCall]]:
    held = ""
    out: list[str] = []
    calls: list[TextCall] = []
    for part in parts:
        text, held, found = scan_calls(held + part, KNOWN)
        out.append(text)
        calls.extend(found)
    out.append(finish_calls(held, KNOWN))
    return "".join(out), calls


def test_paren_call() -> None:
    assert run_known(['web_search(query="протокол MCP")']) == (
        "",
        [TextCall("web_search", '{"query": "протокол MCP"}')],
    )
    assert run_known(["Смотрю. get_weather(city='Москва', day: tomorrow) Готово."]) == (
        "Смотрю.  Готово.",
        [TextCall("get_weather", '{"city": "Москва", "day": "tomorrow"}')],
    )
    assert run_known(["get_time(days=3, exact=true)"])[1] == [
        TextCall("get_time", '{"days": 3, "exact": true}')
    ]


def test_paren_call_split_across_chunks() -> None:
    text, calls = run_known(
        ["Сейчас web_sea", 'rch(query="прот', 'окол MCP")', " Всё."]
    )
    assert text == "Сейчас  Всё."
    assert calls == [TextCall("web_search", '{"query": "протокол MCP"}')]


def test_paren_call_unclosed_cut_at_finish() -> None:
    assert run_known(['Сейчас web_search(query="протокол']) == ("Сейчас ", [])


def test_paren_inside_quotes() -> None:
    assert run_known(['web_search(query="погода (Москва)")']) == (
        "",
        [TextCall("web_search", '{"query": "погода (Москва)"}')],
    )


def test_known_name_in_prose_is_not_a_call() -> None:
    line = "Использую get_weather для прогноза, погода (в Москве) ясная."
    assert run_known([line]) == (line, [])


def test_unknown_name_with_paren_is_not_a_call() -> None:
    assert run_known(["Функция print(x) пишет текст."]) == (
        "Функция print(x) пишет текст.",
        [],
    )
    assert run(['web_search(query="x")']) == ('web_search(query="x")', [])


def test_paren_escaped_quotes() -> None:
    assert run_known(['web_search(query="a \\"b\\" c") Дальше.']) == (
        " Дальше.",
        [TextCall("web_search", '{"query": "a \\"b\\" c"}')],
    )
    assert run_known(['web_search(query="a \\"b c") Дальше.']) == (
        " Дальше.",
        [TextCall("web_search", '{"query": "a \\"b c"}')],
    )
    assert run_known(["web_search(query='it\\'s') Дальше."]) == (
        " Дальше.",
        [TextCall("web_search", '{"query": "it\'s"}')],
    )


def test_paren_apostrophe_in_bare_value() -> None:
    assert run_known(["web_search(query=it's ok) Дальше."]) == (
        " Дальше.",
        [TextCall("web_search", '{"query": "it\'s ok"}')],
    )


def test_paren_longer_known_name() -> None:
    names = frozenset({"get_time", "get_timezone"})
    held = ""
    out: list[str] = []
    found: list[TextCall] = []
    for part in ["Время get_time", "zone тоже"]:
        text, held, calls = scan_calls(held + part, names)
        out.append(text)
        found.extend(calls)
    out.append(finish_calls(held, names))
    assert ("".join(out), found) == ("Время get_timezone тоже", [])
    assert scan_calls("get_timezone(x=1)", names)[2] == [
        TextCall("get_timezone", '{"x": 1}')
    ]


def test_paren_call_after_name_chunk() -> None:
    assert run_known(["Время get_time", '(timezone="Asia/Tokyo")Готово']) == (
        "Время Готово",
        [TextCall("get_time", '{"timezone": "Asia/Tokyo"}')],
    )


def test_paren_call_in_gemma_wrapper() -> None:
    assert run_known(
        ['<|tool_call>call:get_time(timezone="Asia/Tokyo")<tool_call|>Готово.']
    ) == ("Готово.", [TextCall("get_time", '{"timezone": "Asia/Tokyo"}')])
