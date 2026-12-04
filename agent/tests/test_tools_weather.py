import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from livekit.agents import ToolError

from voca.tools.weather import (
    CITY_NEEDED,
    CITY_UNKNOWN,
    WEATHER_FAILED,
    Weather,
)

GEOCODE = {
    "results": [
        {
            "name": "Москва",
            "latitude": 55.75222,
            "longitude": 37.61556,
            "country": "Россия",
        }
    ],
    "generationtime_ms": 0.5,
}
FORECAST = {
    "latitude": 55.75,
    "longitude": 37.625,
    "timezone": "Europe/Moscow",
    "current": {
        "time": "2026-12-02T14:30",
        "interval": 900,
        "temperature_2m": 6.6,
        "weather_code": 3,
        "wind_speed_10m": 4.4,
    },
    "daily": {
        "time": [f"2026-12-{day:02d}" for day in range(2, 9)],
        "weather_code": [3, 63, 71, 0, 1, 2, 95],
        "temperature_2m_max": [7.6, 6.9, 1.2, -2.5, -1.0, 0.4, 3.3],
        "temperature_2m_min": [2.5, 1.6, -3.4, -8.0, -6.6, -4.2, -1.1],
        "precipitation_probability_max": [10, 80, 60, 0, 5, 15, 40],
    },
}


def weather(
    handler: Callable[[httpx.Request], httpx.Response], city: str = ""
) -> tuple[Weather, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(record))
    return Weather(client, city), requests


def open_meteo(request: httpx.Request) -> httpx.Response:
    if request.url.host == "geocoding-api.open-meteo.com":
        return httpx.Response(200, json=GEOCODE)
    return httpx.Response(200, json=FORECAST)


def forecast(tool: Weather, city: str | None, day: str) -> dict[str, Any]:
    return asyncio.run(tool.forecast(city, day))


def test_forecast_requests() -> None:
    tool, requests = weather(open_meteo)
    forecast(tool, "Москва", "today")
    geocode, found = requests
    assert (geocode.url.host, geocode.url.path) == (
        "geocoding-api.open-meteo.com",
        "/v1/search",
    )
    assert geocode.url.params["name"] == "Москва"
    assert geocode.url.params["count"] == "1"
    assert geocode.url.params["language"] == "ru"
    assert (found.url.host, found.url.path) == ("api.open-meteo.com", "/v1/forecast")
    params = found.url.params
    assert params["latitude"] == "55.75222"
    assert params["longitude"] == "37.61556"
    assert params["forecast_days"] == "7"
    assert params["wind_speed_unit"] == "ms"
    assert params["timezone"] == "auto"


def test_forecast_today_tomorrow_week() -> None:
    tool, _ = weather(open_meteo)
    today = forecast(tool, "Москва", "today")
    assert today["city"] == "Москва"
    assert today["country"] == "Россия"
    assert today["day"] == "today"
    assert today["now"] == {"temp_c": 7, "conditions": "пасмурно", "wind_ms": 4}
    assert today["date"] == "2026-12-02"
    assert today["temp_max_c"] == 8
    tomorrow = forecast(tool, "Москва", "tomorrow")
    assert tomorrow["date"] == "2026-12-03"
    assert tomorrow["conditions"] == "дождь"
    assert (tomorrow["temp_max_c"], tomorrow["temp_min_c"]) == (7, 2)
    assert tomorrow["precipitation_chance"] == 80
    assert "now" not in tomorrow
    week = forecast(tool, "Москва", "week")
    assert len(week["days"]) == 7
    assert week["days"][6]["conditions"] == "гроза"


def test_city_default_and_needed() -> None:
    tool, requests = weather(open_meteo, "Город")
    forecast(tool, None, "today")
    assert requests[0].url.params["name"] == "Город"
    tool, requests = weather(open_meteo)
    with pytest.raises(ToolError) as error:
        forecast(tool, None, "today")
    assert error.value.message == CITY_NEEDED
    assert requests == []


def test_city_unknown() -> None:
    tool, _ = weather(lambda _: httpx.Response(200, json={"generationtime_ms": 0.1}))
    with pytest.raises(ToolError) as error:
        forecast(tool, "Нигде", "today")
    assert error.value.message == CITY_UNKNOWN


def test_weather_failed() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    for handler in (lambda _: httpx.Response(500, json={}), timeout):
        tool, _ = weather(handler)
        with pytest.raises(ToolError) as error:
            forecast(tool, "Москва", "today")
        assert error.value.message == WEATHER_FAILED
