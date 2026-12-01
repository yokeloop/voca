import pytest

from voca.conversation.explicit import Request, request, tool_for


@pytest.mark.parametrize(
    "text",
    [
        "Не, я имею в виду попроси Хермеса сходить и посмотреть, какие у меня есть активные задачи в суперпродуктивити.",
        "Я же говорю, поставь Ермесу задачу пойти и посмотреть.",
        "Отправь Hermes задачу: создай каталог /tmp/voca-c01 с файлом a.txt",
        "Поручите агенту найти расписание",
        "скажи Гермесу проверить почту",
    ],
)
def test_request_forces_delegate(text: str) -> None:
    found = request([text])
    assert found is not None
    assert found.text == text
    assert tool_for(found, running=False) == "delegate"


def test_request_in_unanswered_tail() -> None:
    first = "Я же говорю, поставь Ермесу задачу пойти и посмотреть."
    found = request([first, "какие есть заведенные задачи в суперпродуктивти."])
    assert found is not None
    assert found.text == first


@pytest.mark.parametrize(
    "text",
    [
        "Что с поручениями?",
        "Гермес — это кто?",
        "Попроси, что ли, Хермеса",
        "Попроси у мамы ключи от дачи для Хермеса",
        "Давай немножко поправим, давай попросим его создать файл.",
        "Эа, в которой он запишет это расписание.",
    ],
)
def test_no_request(text: str) -> None:
    assert request([text]) is None


def test_more_steers_running_task() -> None:
    found = request(["Попроси его ещё создать b.txt"])
    assert found == Request("Попроси его ещё создать b.txt", False, True)
    assert tool_for(found, running=True) == "steer_task"
    assert tool_for(found, running=False) is None


def test_addressed_more_steers_or_delegates() -> None:
    found = request(["Попроси Хермеса тоже создать b.txt"])
    assert found is not None
    assert tool_for(found, running=True) == "steer_task"
    assert tool_for(found, running=False) == "delegate"
