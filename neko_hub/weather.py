"""Cached Open-Meteo weather client (default city: 深圳)."""

from __future__ import annotations

import logging
import time
from typing import Any

import aiohttp

logger = logging.getLogger("neko_hub.weather")

CITY_COORDS: dict[str, tuple[float, float]] = {
    "深圳": (22.5431, 114.0579),
    "广州": (23.1291, 113.2644),
    "北京": (39.9042, 116.4074),
    "上海": (31.2304, 121.4737),
    "杭州": (30.2741, 120.1551),
    "成都": (30.5728, 104.0668),
    "重庆": (29.5630, 106.5516),
    "武汉": (30.5928, 114.3055),
    "南京": (32.0603, 118.7969),
    "西安": (34.3416, 108.9398),
    "苏州": (31.2989, 120.5853),
    "长沙": (28.2282, 112.9388),
    "香港": (22.3193, 114.1694),
    "珠海": (22.2707, 113.5767),
    "东莞": (23.0207, 113.7518),
}

WMO_LABELS: dict[int, str] = {
    0: "晴",
    1: "晴间多云",
    2: "多云",
    3: "阴",
    45: "有雾",
    48: "冻雾",
    51: "毛毛雨",
    53: "小雨",
    55: "中雨",
    56: "冻雨",
    57: "较强冻雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "米雪",
    80: "阵雨",
    81: "中阵雨",
    82: "强阵雨",
    85: "阵雪",
    86: "强阵雪",
    95: "雷阵雨",
    96: "雷阵雨伴冰雹",
    99: "强雷暴",
}

RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}


class WeatherService:
    """Fetches and caches daily weather summary via Open-Meteo."""

    def __init__(self, cache_ttl_sec: int = 1800) -> None:
        self.cache_ttl_sec = cache_ttl_sec
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._geo_cache: dict[str, tuple[float, float]] = dict(CITY_COORDS)

    async def _resolve_city(self, session: aiohttp.ClientSession, city: str) -> tuple[float, float] | None:
        name = (city or "深圳").strip()
        if name in self._geo_cache:
            return self._geo_cache[name]
        clean = name.rstrip("市省区")
        if clean in self._geo_cache:
            return self._geo_cache[clean]
        try:
            url = "https://geocoding-api.open-meteo.com/v1/search"
            params = {"name": name, "count": 1, "language": "zh", "format": "json"}
            async with session.get(url, params=params) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    results = data.get("results") or []
                    if results:
                        coords = (float(results[0]["latitude"]), float(results[0]["longitude"]))
                        self._geo_cache[name] = coords
                        return coords
        except Exception as exc:
            logger.warning("Geocoding failed for %s: %s", name, exc)
        return None

    async def get_weather(self, city: str = "深圳", force: bool = False) -> dict[str, Any]:
        target_city = (city or "深圳").strip() or "深圳"
        now = time.time()
        if not force and target_city in self._cache:
            ts, cached = self._cache[target_city]
            if now - ts < self.cache_ttl_sec:
                return cached

        timeout = aiohttp.ClientTimeout(total=6.0)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                coords = await self._resolve_city(session, target_city)
                if not coords:
                    coords = CITY_COORDS["深圳"]
                lat, lon = coords
                params = {
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,weather_code",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "timezone": "Asia/Shanghai",
                    "forecast_days": 1,
                }
                async with session.get("https://api.open-meteo.com/v1/forecast", params=params) as resp:
                    if resp.status != 200:
                        raise RuntimeError(f"Open-Meteo HTTP {resp.status}")
                    raw = await resp.json(content_type=None)

            cur = raw.get("current") or {}
            daily = raw.get("daily") or {}
            cur_temp = cur.get("temperature_2m")
            cur_code = int(cur.get("weather_code", (daily.get("weather_code") or [0])[0]))
            t_max = (daily.get("temperature_2m_max") or [None])[0]
            t_min = (daily.get("temperature_2m_min") or [None])[0]
            rain_prob = int((daily.get("precipitation_probability_max") or [0])[0] or 0)
            day_code = int((daily.get("weather_code") or [cur_code])[0])

            label = WMO_LABELS.get(day_code, WMO_LABELS.get(cur_code, "多云"))
            need_umbrella = rain_prob >= 40 or day_code in RAIN_CODES or cur_code in RAIN_CODES

            parts = [f"{target_city}{label}"]
            if t_min is not None and t_max is not None:
                parts.append(f"{round(t_min)}~{round(t_max)}°C")
            elif cur_temp is not None:
                parts.append(f"{round(cur_temp)}°C")
            if need_umbrella:
                parts.append(f"降水{rain_prob}%记得带伞")

            result = {
                "ok": True,
                "city": target_city,
                "condition": label,
                "current_temp": cur_temp,
                "temp_min": t_min,
                "temp_max": t_max,
                "rain_prob": rain_prob,
                "need_umbrella": need_umbrella,
                "summary": "，".join(parts),
                "updated_at": int(now),
            }
            self._cache[target_city] = (now, result)
            return result
        except Exception as exc:
            logger.warning("Weather fetch failed for %s: %s", target_city, exc)
            if target_city in self._cache:
                return self._cache[target_city][1]
            return {
                "ok": False,
                "city": target_city,
                "condition": "未知",
                "need_umbrella": False,
                "summary": f"{target_city}天气暂不可用",
                "error": str(exc),
            }
