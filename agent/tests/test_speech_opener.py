import pytest

from voca.speech.opener import strip_opener


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Кстати, Hermes закончил.", ("Hermes закончил.", "Кстати,")),
        (
            "Кстати\nДата прививки Джерри не зафиксирована в журнале",
            ("Дата прививки Джерри не зафиксирована в журнале", "Кстати"),
        ),
        ("  Кстати — логи чистые.", ("Логи чистые.", "Кстати —")),
        ("Кстати.", ("", "Кстати.")),
        ("Кстати", ("", "Кстати")),
    ],
)
def test_opener_is_cut(text: str, expected: tuple[str, str]) -> None:
    assert strip_opener(text) == expected


@pytest.mark.parametrize(
    "text",
    ["Кстатиxyz есть.", "Да. Кстати, логи чистые.", "Логи чистые.", ""],
)
def test_text_without_opener_is_kept(text: str) -> None:
    assert strip_opener(text) == (text, None)
