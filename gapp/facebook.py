"""Автопубликация главных историй на страницу Facebook через официальный Graph API.

Нужны два значения в .env на сервере: GAPP_FACEBOOK_PAGE_ID (числовой id страницы) и
GAPP_FACEBOOK_TOKEN (бессрочный токен страницы с правом pages_manage_posts). Без них ничего не происходит.
Проверка токена вручную: docker compose exec collector python -m gapp.facebook
"""
import logging
import re
import sys
from datetime import datetime, timedelta

import httpx

from . import config, db
from .telegram import FRESH_HOURS, iso, story_url

log = logging.getLogger("gapp.facebook")
API = "https://graph.facebook.com"


class _HideToken(logging.Filter):
    """Токен может попасть в адрес запроса (проверка), а httpx пишет адреса в журнал: прячем его."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
        except Exception:
            return True
        if "access_token=" in text:
            record.msg, record.args = re.sub(r"access_token=[^&\s\"]+", "access_token=***", text), None
        return True


logging.getLogger("httpx").addFilter(_HideToken())


def enabled() -> bool:
    return bool(config.FACEBOOK_TOKEN and config.FACEBOOK_PAGE_ID)


def base() -> str:
    return f"{API}/{config.FACEBOOK_API_VERSION}"


def message(story) -> str:
    n = story["source_count"]
    word = "изданий пишут об этом" if story["lang"] == "ru" else "nəşr bu barədə yazır"
    return f"{story['title']}\n\n{n} {word} · {story['main_source']}"


def _error(resp: httpx.Response) -> str:
    """Короткое описание ошибки Graph API для журнала (без токена)."""
    try:
        err = resp.json().get("error", {})
    except ValueError:
        return f"HTTP {resp.status_code}"
    hint = " (токен истёк или отозван: нужен новый)" if err.get("code") == 190 else ""
    return f"HTTP {resp.status_code}, код {err.get('code')}: {str(err.get('message', ''))[:200]}{hint}"


def post_top_story(conn, client: httpx.Client, now: datetime) -> dict:
    """За один обход публикует не больше одной истории, не чаще раза в FACEBOOK_GAP_MINUTES."""
    stats = {"facebook": 0}
    if not enabled():
        return stats
    if conn.execute("SELECT COUNT(*) FROM facebook_posted WHERE posted_at >= ?",
                    (iso(now - timedelta(hours=24)),)).fetchone()[0] >= config.FACEBOOK_PER_DAY:
        return stats
    if conn.execute("SELECT COUNT(*) FROM facebook_posted WHERE posted_at > ?",
                    (iso(now - timedelta(minutes=config.FACEBOOK_GAP_MINUTES)),)).fetchone()[0]:
        return stats
    story = conn.execute(
        "SELECT * FROM stories WHERE lang = ? AND hidden = 0 AND source_count >= ? AND last_at >= ? "
        "AND id NOT IN (SELECT story_id FROM facebook_posted) ORDER BY source_count DESC, last_at DESC LIMIT 1",
        (config.FACEBOOK_LANG, config.FACEBOOK_MIN_SOURCES, iso(now - timedelta(hours=FRESH_HOURS))),
    ).fetchone()
    if story is None:
        return stats
    try:
        # Токен идёт в теле запроса, а не в адресе, чтобы не попасть в журналы.
        resp = client.post(f"{base()}/{config.FACEBOOK_PAGE_ID}/feed", data={
            "message": message(story), "link": story_url(story), "access_token": config.FACEBOOK_TOKEN})
    except httpx.HTTPError as exc:
        log.warning("Facebook: %s", type(exc).__name__)
        return stats
    if resp.status_code != 200:
        log.warning("Facebook: %s", _error(resp))
        return stats
    conn.execute("INSERT INTO facebook_posted(story_id, posted_at, post_id) VALUES(?, ?, ?)",
                 (story["id"], iso(now), str(resp.json().get("id", ""))))
    conn.commit()
    stats["facebook"] = 1
    return stats


def check(client: httpx.Client) -> str:
    """Проверяет, что токен рабочий и принадлежит нужной странице. Ничего не публикует."""
    if not enabled():
        return "Facebook выключен: в .env нет GAPP_FACEBOOK_TOKEN или GAPP_FACEBOOK_PAGE_ID."
    try:
        resp = client.get(f"{base()}/{config.FACEBOOK_PAGE_ID}",
                          params={"fields": "id,name", "access_token": config.FACEBOOK_TOKEN})
    except httpx.HTTPError as exc:
        return f"Facebook недоступен: {type(exc).__name__}"
    if resp.status_code != 200:
        return f"Ошибка: {_error(resp)}"
    page = resp.json()
    return f"Токен рабочий. Страница: {page.get('name')} (id {page.get('id')}). Язык постов: {config.FACEBOOK_LANG}."


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    with httpx.Client(timeout=20) as c:
        print(check(c))
    sys.exit(0)
