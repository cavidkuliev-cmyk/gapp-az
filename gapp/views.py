"""Счётчик просмотров без cookies: считаем только число открытий страниц по дням. IP и данные о людях не хранятся."""
import re
from datetime import datetime, timedelta, timezone

BOT = re.compile(r"bot|crawl|spider|slurp|preview|monitor|headless|python-|curl|wget|facebookexternalhit|"
                 r"telegram|whatsapp|uptime|lighthouse|go-http", re.I)


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def is_bot(request) -> bool:
    ua = request.headers.get("user-agent", "")
    return not ua or bool(BOT.search(ua)) or request.headers.get("purpose") in ("prefetch", "preview")


def count(conn, request, story_id: int | None = None) -> None:
    """Прибавляет просмотр сайта и, если указана, истории. Роботы не считаются."""
    if is_bot(request):
        return
    day = today()
    for kind, key in (("site", 0), *((("story", story_id),) if story_id else ())):
        conn.execute(
            "INSERT INTO views(day, kind, key, views) VALUES(?, ?, ?, 1) "
            "ON CONFLICT(day, kind, key) DO UPDATE SET views = views + 1", (day, kind, key))


def report(conn, days: int = 7, top: int = 15) -> dict:
    since = (datetime.now(timezone.utc) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    per_day = conn.execute(
        "SELECT day, views FROM views WHERE kind = 'site' AND day >= ? ORDER BY day DESC", (since,)).fetchall()
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    stories = conn.execute(
        "SELECT s.id, s.title, s.lang, s.slug, SUM(v.views) AS views FROM views v JOIN stories s ON s.id = v.key "
        "WHERE v.kind = 'story' AND v.day >= ? GROUP BY s.id ORDER BY views DESC LIMIT ?",
        (yesterday, top)).fetchall()
    return {"per_day": per_day, "stories": stories, "total": sum(r["views"] for r in per_day)}
