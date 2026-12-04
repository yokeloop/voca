from typing import Any

import httpx
from livekit.agents import ToolError

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
CITY_NEEDED = "Назови город"
CITY_UNKNOWN = "Город не найден: назови официальное название в именительном падеже"
WEATHER_FAILED = "Погода сейчас недоступна"
CONDITIONS: dict[int, str] = {
    0: "ясно",
    1: "преимущественно ясно",
    2: "переменная облачность",
    3: "пасмурно",
    45: "туман",
    48: "туман",
    51: "морось",
    53: "морось",
    55: "морось",
    56: "ледяная морось",
    57: "ледяная морось",
    61: "небольшой дождь",
    63: "дождь",
    65: "сильный дождь",
    66: "ледяной дождь",
    67: "ледяной дождь",
    71: "небольшой снег",
    73: "снег",
    75: "сильный снег",
    77: "снежная крупа",
    80: "ливень",
    81: "ливень",
    82: "сильный ливень",
    85: "снегопад",
    86: "снегопад",
    95: "гроза",
    96: "гроза с градом",
    99: "гроза с градом",
}


def conditions(code: int) -> str:
    return CONDITIONS.get(code, "без данных")


def day_view(daily: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "date": daily["time"][index],
        "conditions": conditions(daily["weather_code"][index]),
        "temp_max_c": round(daily["temperature_2m_max"][index]),
        "temp_min_c": round(daily["temperature_2m_min"][index]),
        "precipitation_chance": daily["precipitation_probability_max"][index],
    }


class Weather:
    def __init__(self, client: httpx.AsyncClient, city: str) -> None:
        self.client = client
        self.city = city

    async def forecast(self, city: str | None, day: str) -> dict[str, Any]:
        name = (city or self.city).strip()
        if not name:
            raise ToolError(CITY_NEEDED)
        try:
            found = await self._get(
                GEOCODE_URL,
                {"name": name, "count": 1, "language": "ru", "format": "json"},
            )
            results = found.get("results")
            if not results:
                raise ToolError(CITY_UNKNOWN)
            place = results[0]
            data = await self._get(
                FORECAST_URL,
                {
                    "latitude": place["latitude"],
                    "longitude": place["longitude"],
                    "current": "temperature_2m,weather_code,wind_speed_10m",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                    "precipitation_probability_max",
                    "timezone": "auto",
                    "forecast_days": 7,
                    "wind_speed_unit": "ms",
                },
            )
            common = {
                "city": place["name"],
                "country": place.get("country", ""),
                "day": day,
            }
            daily = data["daily"]
            if day == "tomorrow":
                return {**common, **day_view(daily, 1)}
            if day == "week":
                return {**common, "days": [day_view(daily, n) for n in range(7)]}
            current = data["current"]
            now = {
                "temp_c": round(current["temperature_2m"]),
                "conditions": conditions(current["weather_code"]),
                "wind_ms": round(current["wind_speed_10m"]),
            }
            return {**common, "now": now, **day_view(daily, 0)}
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as error:
            raise ToolError(WEATHER_FAILED) from error

    async def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        response = await self.client.get(url, params=params)
        if response.status_code != 200:
            raise ValueError(response.status_code)
        body = response.json()
        if not isinstance(body, dict):
            raise TypeError(type(body))
        return body
