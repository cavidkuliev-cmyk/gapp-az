"""Полезное: официальный курс валют ЦБ Азербайджана и погода в Баку.

Курс: https://www.cbar.az/currencies/DD.MM.YYYY.xml (открытые данные Центрального банка).
Погода: MET Norway Locationforecast (открытый API, нужен честный User-Agent и ссылка на источник).
Результат лежит в таблице meta, страницы и полоска сверху читают только её.
"""
import json
import logging
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import httpx

from . import config

log = logging.getLogger("gapp.info")

CBAR_URL = "https://www.cbar.az/currencies/{}.xml"
MET_URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
BAKU = (40.4093, 49.8671)
TZ = timezone(timedelta(hours=4))                      # Баку: UTC+4 без перехода на летнее время
CURRENCIES = ("USD", "EUR", "RUB", "TRY", "GBP", "GEL")
RATES_EVERY = timedelta(hours=3)
WEATHER_EVERY = timedelta(minutes=30)

# Описание погоды по коду MET (без суффикса _day/_night и без light/heavy).
CONDITIONS = {
    "clearsky": ("Ясно", "Aydın"), "fair": ("Малооблачно", "Az buludlu"),
    "partlycloudy": ("Переменная облачность", "Dəyişkən buludlu"), "cloudy": ("Облачно", "Buludlu"),
    "fog": ("Туман", "Duman"), "rain": ("Дождь", "Yağış"), "snow": ("Снег", "Qar"),
    "sleet": ("Дождь со снегом", "Yağış və qar"), "thunder": ("Гроза", "Ildırım"),
}


def condition(symbol: str, lang: str) -> str:
    code = (symbol or "").split("_")[0].replace("light", "").replace("heavy", "")
    key = "thunder" if "thunder" in code else code.replace("showers", "").strip() or "cloudy"
    names = CONDITIONS.get(key, CONDITIONS["cloudy"])
    return names[1] if lang == "az" else names[0]


def parse_rates(xml_bytes: bytes) -> dict:
    """{код: курс за 1 единицу}; пусто, если разбор не удался."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return {}
    result = {}
    for node in root.iter("Valute"):
        code = node.get("Code", "")
        try:
            nominal = float((node.findtext("Nominal") or "1").replace(" ", "").replace(",", "."))
            value = float((node.findtext("Value") or "").replace(",", "."))
        except ValueError:
            continue
        if code in CURRENCIES and nominal > 0 and value > 0:
            result[code] = value / nominal
    return result


def _day_rates(client: httpx.Client, day: datetime) -> dict:
    response = client.get(CBAR_URL.format(day.strftime("%d.%m.%Y")))
    return parse_rates(response.content) if response.status_code == 200 else {}


def fetch_rates(client: httpx.Client, now: datetime) -> dict | None:
    """Последний доступный курс и предыдущий (для стрелки изменения)."""
    today = now.astimezone(TZ)
    found = []
    for back in range(0, 7):
        day = today - timedelta(days=back)
        rates = _day_rates(client, day)
        if rates:
            found.append((day.strftime("%Y-%m-%d"), rates))
            if len(found) == 2:
                break
    if not found:
        return None
    (date, current), prev = found[0], (found[1][1] if len(found) > 1 else {})
    return {"date": date, "rates": {c: {"value": v, "prev": prev.get(c)} for c, v in current.items()}}


def parse_weather(payload: dict) -> dict | None:
    series = (payload.get("properties") or {}).get("timeseries") or []
    if not series:
        return None
    first = series[0]["data"]
    details = first["instant"]["details"]
    symbol = ((first.get("next_1_hours") or first.get("next_6_hours") or {}).get("summary") or {}).get("symbol_code", "")
    days: dict[str, list[float]] = {}
    symbols: dict[str, str] = {}
    for point in series:
        local = datetime.fromisoformat(point["time"].replace("Z", "+00:00")).astimezone(TZ)
        temp = point["data"]["instant"]["details"].get("air_temperature")
        if temp is None:
            continue
        days.setdefault(local.strftime("%Y-%m-%d"), []).append(temp)
        if local.hour == 12:
            code = ((point["data"].get("next_6_hours") or {}).get("summary") or {}).get("symbol_code")
            if code:
                symbols[local.strftime("%Y-%m-%d")] = code
    forecast = [{"date": d, "min": min(t), "max": max(t), "symbol": symbols.get(d, "")}
                for d, t in sorted(days.items())[:5]]
    return {"temp": details.get("air_temperature"), "wind": details.get("wind_speed"),
            "humidity": details.get("relative_humidity"), "symbol": symbol, "forecast": forecast,
            "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def fetch_weather(client: httpx.Client) -> dict | None:
    response = client.get(MET_URL, params={"lat": f"{BAKU[0]:.4f}", "lon": f"{BAKU[1]:.4f}"})
    if response.status_code != 200:
        return None
    return parse_weather(response.json())


def _meta_get(conn, key: str):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _meta_set(conn, key: str, value: dict) -> None:
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, json.dumps(value, ensure_ascii=False)))


def refresh(conn, client: httpx.Client, now: datetime) -> dict:
    """Обновляет курс и погоду, если пора. Сбой одного не мешает другому."""
    stats = {"rates": 0, "weather": 0}
    for key, every, fetch in (("info:rates", RATES_EVERY, lambda: fetch_rates(client, now)),
                              ("info:weather", WEATHER_EVERY, lambda: fetch_weather(client))):
        last = _meta_get(conn, key + ":checked")
        if last and now - datetime.fromisoformat(last["at"]) < every:
            continue
        _meta_set(conn, key + ":checked", {"at": now.isoformat()})   # при сбое повторим не раньше срока
        try:
            data = fetch()
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("не удалось обновить %s", key)
            data = None
        if data:
            _meta_set(conn, key, data)
            stats[key.split(":")[1]] = 1
    conn.commit()
    return stats


_cache: dict = {"at": 0.0, "value": None}


def current(conn) -> dict:
    """Данные для страниц и полоски; кэш на минуту, чтобы не ходить в базу на каждый показ."""
    if time.monotonic() - _cache["at"] > 60 or _cache["value"] is None:
        _cache["value"] = {"rates": _meta_get(conn, "info:rates"), "weather": _meta_get(conn, "info:weather")}
        _cache["at"] = time.monotonic()
    return _cache["value"]
