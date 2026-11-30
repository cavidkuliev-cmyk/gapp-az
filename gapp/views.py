"""Счётчик просмотров без cookies: считаем только число открытий страниц по дням. IP и данные о людях не хранятся."""
import hashlib
import os
import re
import time
from datetime import datetime, timedelta, timezone

BOT = re.compile(r"bot|crawl|spider|slurp|preview|monitor|headless|python-|curl|wget|facebookexternalhit|"
                 r"telegram|whatsapp|uptime|lighthouse|go-http|scrapy|httpclient|okhttp|java/|libwww|axios|"
                 r"node-fetch|ahrefs|semrush|mj12|dotbot|yandex|baidu|bing|duckduck|petal|seznam|archive", re.I)
SALT = os.urandom(8)                       # случайная соль живёт только в памяти процесса
RATE_WINDOW, RATE_LIMIT = 60, 25           # больше 25 страниц в минуту с одного посетителя: это не человек
_recent: dict[bytes, list[float]] = {}


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def family(ua: str) -> str:
    """Грубое название браузера и системы для статистики: «Chrome / Windows». Строка User-Agent целиком не хранится."""
    browser = next((n for n, key in (("Edge", "Edg/"), ("Opera", "OPR/"), ("Firefox", "Firefox/"),
                                      ("Chrome", "Chrome/"), ("Safari", "Safari/")) if key in ua), "другое")
    system = next((n for n, key in (("Android", "Android"), ("iOS", "iPhone"), ("iOS", "iPad"), ("Windows", "Windows"),
                                     ("Mac", "Macintosh"), ("Linux", "Linux")) if key in ua), "другое")
    return f"{browser} / {system}"


def _too_fast(request, now: float) -> bool:
    """Слишком частые обращения с одного адреса. Адрес сразу превращается в хэш с солью и нигде не сохраняется."""
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "")
    who = hashlib.sha256(SALT + ip.encode() + request.headers.get("user-agent", "").encode()).digest()[:8]
    stamps = [t for t in _recent.get(who, []) if now - t < RATE_WINDOW] + [now]
    _recent[who] = stamps
    if len(_recent) > 5000:                # память не растёт без конца
        for key in [k for k, v in _recent.items() if now - v[-1] > RATE_WINDOW]:
            del _recent[key]
    return len(stamps) > RATE_LIMIT


def classify(request) -> str:
    """human: считаем; bot: явный робот; suspect: похож на программу (нет языка в заголовках, слишком быстро)."""
    ua = request.headers.get("user-agent", "")
    if not ua or BOT.search(ua) or request.headers.get("purpose") in ("prefetch", "preview"):
        return "bot"
    if not request.headers.get("accept-language") or _too_fast(request, time.time()):
        return "suspect"
    return "human"


def is_bot(request) -> bool:
    return classify(request) != "human"


def _add(conn, day: str, kind: str, key: int | str) -> None:
    conn.execute(
        "INSERT INTO views(day, kind, key, views) VALUES(?, ?, ?, 1) "
        "ON CONFLICT(day, kind, key) DO UPDATE SET views = views + 1", (day, kind, key))


def count(conn, request, story_id: int | None = None, section: str = "story") -> None:
    """Прибавляет просмотр сайта, раздела (home / rubric / story) и истории. Роботы и подозрительные запросы
    считаются отдельно (kind = suspect) и в просмотры не входят."""
    verdict = classify(request)
    day = today()
    if verdict != "human":
        if verdict == "suspect":
            _add(conn, day, "suspect", 0)
        return
    _add(conn, day, "site", 0)
    _add(conn, day, "section:" + section, 0)
    _add(conn, day, "ua:" + family(request.headers.get("user-agent", "")), 0)
    if story_id:
        _add(conn, day, "story", story_id)


def report(conn, days: int = 7, top: int = 15) -> dict:
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    per_day = conn.execute(
        "SELECT day, views FROM views WHERE kind = 'site' AND day >= ? ORDER BY day DESC", (since,)).fetchall()
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    stories = conn.execute(
        "SELECT s.id, s.title, s.lang, s.slug, SUM(v.views) AS views FROM views v JOIN stories s ON s.id = v.key "
        "WHERE v.kind = 'story' AND v.day >= ? GROUP BY s.id ORDER BY views DESC LIMIT ?",
        (yesterday, top)).fetchall()
    day = today()
    sections = conn.execute(
        "SELECT substr(kind, 9) AS name, views FROM views WHERE day = ? AND kind LIKE 'section:%' "
        "ORDER BY views DESC", (day,)).fetchall()
    agents = conn.execute(
        "SELECT substr(kind, 4) AS name, views FROM views WHERE day = ? AND kind LIKE 'ua:%' "
        "ORDER BY views DESC LIMIT 8", (day,)).fetchall()
    suspect = conn.execute("SELECT views FROM views WHERE day = ? AND kind = 'suspect'", (day,)).fetchone()
    return {"per_day": per_day, "stories": stories, "total": sum(r["views"] for r in per_day),
            "sections": sections, "agents": agents, "suspect": suspect["views"] if suspect else 0}
