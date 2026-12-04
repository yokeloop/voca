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
