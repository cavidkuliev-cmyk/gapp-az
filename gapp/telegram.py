"""Автопубликация главных историй в Telegram-канал. Токен бота лежит только в окружении сервера."""
import logging
import re
from datetime import datetime, timedelta, timezone
from html import escape

import httpx

from . import config

log = logging.getLogger("gapp.telegram")
API = "https://api.telegram.org"
FRESH_HOURS = 6


class _HideToken(logging.Filter):
    """Токен бота входит в адрес запроса, а httpx пишет адреса в журнал: прячем его."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
        except Exception:
            return True
        if "/bot" in text:
            record.msg, record.args = re.sub(r"/bot[^/\s\"]+", "/bot***", text), None
        return True


logging.getLogger("httpx").addFilter(_HideToken())


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def enabled() -> bool:
    return bool(config.TELEGRAM_TOKEN and config.TELEGRAM_CHANNEL)


def story_url(story) -> str:
    return f"{config.SITE_URL}{config.I18N[story['lang']]['story']}{story['slug']}-{story['id']}"


def message(story) -> str:
    n = story["source_count"]
    word = "изданий" if story["lang"] == "ru" else "nəşr"
    return f"<b>{escape(story['title'])}</b>\n\n{n} {word} · {escape(story['main_source'])}\n{story_url(story)}"


def post_top_story(conn, client: httpx.Client, now: datetime) -> dict:
    """За один обход публикует не больше одной истории: самую обсуждаемую из свежих, о которой ещё не писали."""
    stats = {"telegram": 0}
    if not enabled():
        return stats
    day_ago = iso(now - timedelta(hours=24))
    if conn.execute("SELECT COUNT(*) FROM telegram_posted WHERE posted_at >= ?", (day_ago,)).fetchone()[0] \
            >= config.TELEGRAM_PER_DAY:
        return stats
    story = conn.execute(
        "SELECT * FROM stories WHERE lang = ? AND hidden = 0 AND source_count >= ? AND last_at >= ? "
        "AND id NOT IN (SELECT story_id FROM telegram_posted) ORDER BY source_count DESC, last_at DESC LIMIT 1",
        (config.TELEGRAM_LANG, config.TELEGRAM_MIN_SOURCES, iso(now - timedelta(hours=FRESH_HOURS))),
    ).fetchone()
    if story is None:
        return stats
    try:
        resp = client.post(f"{API}/bot{config.TELEGRAM_TOKEN}/sendMessage", json={
            "chat_id": config.TELEGRAM_CHANNEL, "text": message(story), "parse_mode": "HTML"})
    except httpx.HTTPError as exc:
        log.warning("Telegram: %s", type(exc).__name__)
        return stats
    if resp.status_code != 200:
        log.warning("Telegram: HTTP %s (проверьте токен, адрес канала и права бота)", resp.status_code)
        return stats
    conn.execute("INSERT INTO telegram_posted(story_id, posted_at) VALUES(?, ?)", (story["id"], iso(now)))
    conn.commit()
    stats["telegram"] = 1
    return stats
