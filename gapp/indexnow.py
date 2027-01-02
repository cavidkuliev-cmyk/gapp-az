"""IndexNow: сообщаем Bing и Яндексу о новых сюжетах, открытых для поиска, сразу после появления.

Ключ создаётся сам при первом запуске и хранится в таблице meta; сайт отдаёт его файлом
/<ключ>.txt, по которому поисковики проверяют, что запрос пришёл от владельца. Google IndexNow
не поддерживает, ему хватает карт сайта. Проверка: python -m gapp.indexnow (ничего не отправляет).
"""
import json
import logging
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

from . import config, db

log = logging.getLogger("gapp.indexnow")
PAUSE_MINUTES = 60          # после отказа всех поисковиков пробуем снова через час
KEY_RE = re.compile(r"[a-f0-9]{32}")


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _meta(conn, key: str) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else ""


def _set_meta(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, value))


def get_key(conn, create: bool = True) -> str:
    """Ключ IndexNow из базы; если его нет и create, создаётся новый (32 шестнадцатеричных символа)."""
    key = _meta(conn, "indexnow_key")
    if not KEY_RE.fullmatch(key) and create:
        key = secrets.token_hex(16)
        _set_meta(conn, "indexnow_key", key)
        conn.commit()
    return key if KEY_RE.fullmatch(key) else ""


def key_url(key: str) -> str:
    return f"{config.SITE_URL}/{key}.txt"


def story_url(row) -> str:
    return f"{config.SITE_URL}{config.I18N[row['lang']]['story']}{row['slug']}-{row['id']}"


def pending(conn, now: datetime, limit: int | None = None) -> list:
    """Свежие сюжеты, открытые для поиска, о которых ещё не сообщали."""
    return conn.execute(
        f"SELECT id, slug, lang FROM stories WHERE {db.indexable_sql()} AND first_at >= ? "
        "AND id NOT IN (SELECT story_id FROM indexnow_sent) ORDER BY first_at DESC LIMIT ?",
        (config.INDEX_MIN_SOURCES, iso(now - timedelta(hours=config.INDEXNOW_HOURS)),
         limit or config.INDEXNOW_BATCH),
    ).fetchall()


def submit(client: httpx.Client, key: str, urls: list[str]) -> dict[str, str]:
    """Отправляет список адресов каждому поисковику. Ответ: {адрес поисковика: код или ошибка}."""
    payload = {"host": urlsplit(config.SITE_URL).hostname, "key": key, "keyLocation": key_url(key), "urlList": urls}
    result = {}
    for endpoint in config.INDEXNOW_ENDPOINTS:
        try:
            resp = client.post(endpoint, json=payload, timeout=20)
            result[endpoint] = str(resp.status_code)
            if resp.status_code not in (200, 202) and resp.text.strip():
                # Причина отказа из ответа поисковика, коротко: видна в проверке python -m gapp.indexnow.
                result[endpoint] += " " + " ".join(resp.text.split())[:300]
        except httpx.HTTPError as exc:
            result[endpoint] = f"error: {type(exc).__name__}"
    return result


def run(conn, client: httpx.Client, now: datetime) -> dict:
    stats = {"indexnow": 0}
    if not config.INDEXNOW_ON or not config.INDEXNOW_ENDPOINTS:
        return stats
    if _meta(conn, "indexnow_pause_until") > iso(now):
        return stats
    rows = pending(conn, now)
    if not rows:
        return stats
    key = get_key(conn)
    result = submit(client, key, [story_url(r) for r in rows])
    ok = any(code.split(" ", 1)[0] in ("200", "202") for code in result.values())
    _set_meta(conn, "indexnow_last", json.dumps({"at": iso(now), "urls": len(rows), "result": result}))
    if ok:
        conn.executemany("INSERT OR IGNORE INTO indexnow_sent(story_id, sent_at) VALUES(?, ?)",
                         [(r["id"], iso(now)) for r in rows])
        conn.execute("DELETE FROM indexnow_sent WHERE sent_at < ?", (iso(now - timedelta(days=30)),))
        stats["indexnow"] = len(rows)
    else:
        _set_meta(conn, "indexnow_pause_until", iso(now + timedelta(minutes=PAUSE_MINUTES)))
        log.warning("IndexNow: поисковики не приняли %d адресов: %s", len(rows), result)
    conn.commit()
    return stats


def main() -> None:
    """Состояние: включено ли, ключ, адрес файла ключа, последняя отправка, сколько ждёт. Ничего не отправляет."""
    with db.session() as conn:
        key = get_key(conn)
        now = datetime.now(timezone.utc)
        print(f"IndexNow: {'включён' if config.INDEXNOW_ON else 'выключен (GAPP_INDEXNOW=0)'}")
        print(f"Поисковики: {', '.join(config.INDEXNOW_ENDPOINTS) or 'нет'}")
        print(f"Файл ключа: {key_url(key)}")
        day = conn.execute("SELECT COUNT(*) FROM indexnow_sent WHERE sent_at >= ?",
                           (iso(now - timedelta(days=1)),)).fetchone()[0]
        print(f"Отправлено за сутки: {day}, ждут отправки: {len(pending(conn, now, limit=10000))}")
        last = _meta(conn, "indexnow_last")
        print(f"Последняя отправка: {last or 'ещё не было'}")
        pause = _meta(conn, "indexnow_pause_until")
        if pause > iso(now):
            print(f"Пауза после отказа до {pause} (UTC)")
    if "--reset-pause" in sys.argv[1:]:
        with db.session() as conn:
            conn.execute("DELETE FROM meta WHERE key = 'indexnow_pause_until'")
        print("Пауза снята.")


if __name__ == "__main__":
    main()
