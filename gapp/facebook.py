"""Автопубликация на страницу Facebook через официальный Graph API: подборка из 5 главных историй раз в 2 часа.

Нужны два значения в .env на сервере: GAPP_FACEBOOK_PAGE_ID (числовой id страницы) и
GAPP_FACEBOOK_TOKEN (бессрочный токен страницы с правом pages_manage_posts). Без них ничего не происходит.
Проверка токена вручную: docker compose exec collector python -m gapp.facebook (с --now ещё и выставит подборку)
"""
import logging
import re
import sys
from datetime import datetime, timedelta, timezone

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


def _limits_reached(conn, now: datetime, gap_minutes: int) -> bool:
    """Суточный лимит постов (подборка считается одним постом) и пауза после прошлого поста."""
    if conn.execute("SELECT COUNT(DISTINCT posted_at) FROM facebook_posted WHERE posted_at >= ?",
                    (iso(now - timedelta(hours=24)),)).fetchone()[0] >= config.FACEBOOK_PER_DAY:
        return True
    return bool(conn.execute("SELECT COUNT(*) FROM facebook_posted WHERE posted_at > ?",
                             (iso(now - timedelta(minutes=gap_minutes)),)).fetchone()[0])


def _publish(conn, client: httpx.Client, now: datetime, stories, fields: dict) -> bool:
    try:
        # Токен идёт в теле запроса, а не в адресе, чтобы не попасть в журналы.
        resp = client.post(f"{base()}/{config.FACEBOOK_PAGE_ID}/feed",
                           data={**fields, "access_token": config.FACEBOOK_TOKEN})
    except httpx.HTTPError as exc:
        log.warning("Facebook: %s", type(exc).__name__)
        return False
    if resp.status_code != 200:
        log.warning("Facebook: %s", _error(resp))
        return False
    post_id = str(resp.json().get("id", ""))
    conn.executemany("INSERT OR IGNORE INTO facebook_posted(story_id, posted_at, post_id) VALUES(?, ?, ?)",
                     [(st["id"], iso(now), post_id) for st in stories])
    conn.commit()
    return True


def digest_message(stories) -> str:
    head = "Главное за последние часы на Gapp.az" if stories[0]["lang"] == "ru" else "Son saatların əsas xəbərləri — Gapp.az"
    items = [f"{n}. {st['title']}\n{story_url(st)}" for n, st in enumerate(stories, 1)]
    return head + "\n\n" + "\n\n".join(items)


def post_digest(conn, client: httpx.Client, now: datetime, ignore_gap: bool = False) -> dict:
    """Раз в FACEBOOK_DIGEST_HOURS часа: подборка из FACEBOOK_DIGEST_SIZE главных историй за это время,
    заголовок и ссылка на каждую. Истории, уже бывшие в прошлых постах, не повторяются."""
    stats = {"facebook": 0}
    hours = config.FACEBOOK_DIGEST_HOURS
    if not enabled() or _limits_reached(conn, now, 0 if ignore_gap else hours * 60 - 5):
        return stats
    stories = conn.execute(
        "SELECT * FROM stories WHERE lang = ? AND hidden = 0 AND source_count >= ? AND last_at >= ? "
        "AND id NOT IN (SELECT story_id FROM facebook_posted) ORDER BY source_count DESC, last_at DESC LIMIT ?",
        (config.FACEBOOK_LANG, config.FACEBOOK_DIGEST_MIN_SOURCES, iso(now - timedelta(hours=hours)),
         config.FACEBOOK_DIGEST_SIZE),
    ).fetchall()
    if len(stories) < min(3, config.FACEBOOK_DIGEST_SIZE):
        return stats
    if _publish(conn, client, now, stories, {"message": digest_message(stories)}):
        stats["facebook"] = 1
    return stats


def post_top_story(conn, client: httpx.Client, now: datetime) -> dict:
    """Режим single: за один обход не больше одной истории, не чаще раза в FACEBOOK_GAP_MINUTES."""
    stats = {"facebook": 0}
    if not enabled() or _limits_reached(conn, now, config.FACEBOOK_GAP_MINUTES):
        return stats
    story = conn.execute(
        "SELECT * FROM stories WHERE lang = ? AND hidden = 0 AND source_count >= ? AND last_at >= ? "
        "AND id NOT IN (SELECT story_id FROM facebook_posted) ORDER BY source_count DESC, last_at DESC LIMIT 1",
        (config.FACEBOOK_LANG, config.FACEBOOK_MIN_SOURCES, iso(now - timedelta(hours=FRESH_HOURS))),
    ).fetchone()
    if story is not None and _publish(conn, client, now, [story],
                                      {"message": message(story), "link": story_url(story)}):
        stats["facebook"] = 1
    return stats


def run(conn, client: httpx.Client, now: datetime) -> dict:
    """Шаг сборщика: подборка (по умолчанию) или по одной истории (GAPP_FACEBOOK_MODE=single)."""
    if config.FACEBOOK_MODE == "single":
        return post_top_story(conn, client, now)
    return post_digest(conn, client, now)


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
        if "--now" in sys.argv and enabled():   # выставить подборку сразу, без паузы и лимита
            config.FACEBOOK_PER_DAY = 10 ** 6
            conn = db.connect()
            ok = post_digest(conn, c, datetime.now(timezone.utc), ignore_gap=True)["facebook"]
            print("Подборка опубликована." if ok else "Подборка не опубликована: мало новых историй или ошибка выше.")
