from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from livekit.agents import ToolError

WEEKDAYS = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)
MONTHS = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)
ZONE_UNKNOWN = "Неизвестный часовой пояс: назови пояс IANA, например Asia/Tokyo"


def time_view(now: datetime, zone: str) -> dict[str, str]:
    return {
        "timezone": zone,
        "time": now.strftime("%H:%M"),
        "date": f"{WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]} {now.year}",
    }


def now_in(timezone: str | None) -> dict[str, str]:
    if not timezone or not timezone.strip():
        return time_view(datetime.now().astimezone(), "local")
    name = timezone.strip()
    try:
        zone = ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ToolError(ZONE_UNKNOWN) from error
    return time_view(datetime.now(zone), name)
