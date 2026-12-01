"""Дайджест дня: главные сюжеты суток одной сводкой на сайте и в Telegram-канале.

Раз в сутки после GAPP_DIGEST_HOUR (по Баку) сборщик берёт сюжеты, о которых написало больше всего изданий.
По умолчанию дайджест состоит только из заголовков и выходит только на сайте. Отдельно включаются:
GAPP_DIGEST_AI=1 вместе с ANTHROPIC_API_KEY (Claude пишет к каждому сюжету короткий пересказ по заголовкам
и анонсам изданий) и GAPP_DIGEST_TELEGRAM=1 (русский дайджест уходит в Telegram-канал).

Собрать вручную: python -m gapp.digest (заново за сегодня: --redo).
"""
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from html import escape

import httpx

from . import config, telegram

log = logging.getLogger("gapp.digest")
TZ = timezone(timedelta(hours=4))          # Баку
API_URL = "https://api.anthropic.com/v1/messages"
MIN_ITEMS = 3                              # меньше трёх сюжетов за день: дайджест не выпускаем
TEXT_LIMIT = 400

SYSTEM = {
    "ru": (
        "Ты редактор новостного агрегатора Gapp.az. Тебе дают пронумерованные события дня: заголовки и анонсы "
        "изданий. Для каждого события напиши пересказ на русском языке: одно или два предложения, до 280 знаков, "
        "нейтрально, без оценок и без обращений к читателю. Используй только факты из присланного текста, ничего "
        "не добавляй от себя. Не повторяй заголовок дословно и не называй издания. Ответ: только JSON-массив строк, "
        "по одной строке на событие, в том же порядке."
    ),
    "az": (
        "Sən Gapp.az xəbər aqreqatorunun redaktorusan. Sənə günün nömrələnmiş hadisələri verilir: nəşrlərin "
        "başlıqları və anonsları. Hər hadisə üçün Azərbaycan dilində qısa xülasə yaz: bir və ya iki cümlə, 280 "
        "işarəyə qədər, neytral, qiymətləndirmə və oxucuya müraciət olmadan. Yalnız göndərilən mətndəki faktlardan "
        "istifadə et, özündən heç nə əlavə etmə. Başlığı sözbəsöz təkrarlama və nəşrlərin adını çəkmə. Cavab: yalnız "
        "sətirlərdən ibarət JSON massivi, hər hadisəyə bir sətir, eyni ardıcıllıqla."
    ),
}


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ai_enabled() -> bool:
    return bool(config.DIGEST_AI and config.ANTHROPIC_API_KEY)


def date_label(day: str, lang: str) -> str:
    date = datetime.strptime(day, "%Y-%m-%d")
    return f"{date.day} {config.I18N[lang]['months'][date.month - 1]}"


def pick_stories(conn, lang: str, now: datetime) -> list:
    return conn.execute(
        "SELECT * FROM stories WHERE lang = ? AND hidden = 0 AND source_count >= 2 AND last_at >= ? "
        "ORDER BY source_count DESC, last_at DESC LIMIT ?",
        (lang, iso(now - timedelta(hours=24)), config.DIGEST_SIZE)).fetchall()


def build_prompt(conn, stories) -> str:
    parts = []
    for n, story in enumerate(stories, 1):
        articles = conn.execute(
            "SELECT title, summary FROM articles WHERE story_id = ? ORDER BY length(summary) DESC LIMIT 3",
            (story["id"],)).fetchall()
        lines = [f"{a['title']}. {a['summary'][:400]}".strip() for a in articles] or [story["title"]]
        parts.append(f"Событие {n}\n" + "\n".join(lines))
    return "\n\n".join(parts)


def parse_reply(text: str, count: int) -> list[str] | None:
    """Достаёт из ответа модели JSON-массив из count строк; иначе None."""
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return None
    if not isinstance(data, list) or len(data) != count or not all(isinstance(x, str) and x.strip() for x in data):
        return None
    return [" ".join(x.split())[:TEXT_LIMIT] for x in data]


def ai_texts(conn, client: httpx.Client, stories, lang: str) -> list[str] | None:
    """Пересказы от Claude или None: нет ключа, сбой связи, отказ API, ответ не по форме."""
    if not ai_enabled():
        return None
    try:
        resp = client.post(
            API_URL, timeout=90,
            headers={"x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01"},
            json={"model": config.DIGEST_MODEL, "max_tokens": 2000, "system": SYSTEM[lang],
                  "messages": [{"role": "user", "content": build_prompt(conn, stories)}]})
    except httpx.HTTPError as exc:
        log.warning("дайджест: нет связи с Claude API (%s)", type(exc).__name__)
        return None
    if resp.status_code != 200:
        log.warning("дайджест: Claude API ответил HTTP %s (проверьте ключ и баланс)", resp.status_code)
        return None
    try:
        text = "".join(b.get("text", "") for b in resp.json()["content"] if b.get("type") == "text")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    texts = parse_reply(text, len(stories))
    if texts is None:
        log.warning("дайджест: ответ модели не разобран, выпускаем без пересказов")
    return texts


def build(conn, client: httpx.Client, now: datetime, lang: str, redo: bool = False) -> bool:
    day = now.astimezone(TZ).strftime("%Y-%m-%d")
    if not redo and conn.execute("SELECT 1 FROM digests WHERE day = ? AND lang = ?", (day, lang)).fetchone():
        return False
    stories = pick_stories(conn, lang, now)
    if len(stories) < MIN_ITEMS:
        return False
    texts = ai_texts(conn, client, stories, lang)
    items = [{"id": s["id"], "slug": s["slug"], "lang": lang, "title": s["title"], "sources": s["source_count"],
              "text": texts[n] if texts else ""} for n, s in enumerate(stories)]
    conn.execute(
        "INSERT INTO digests(day, lang, items, ai, created_at) VALUES(?, ?, ?, ?, ?) "
        "ON CONFLICT(day, lang) DO UPDATE SET items = excluded.items, ai = excluded.ai, created_at = excluded.created_at",
        (day, lang, json.dumps(items, ensure_ascii=False), int(bool(texts)), iso(now)))
    conn.commit()
    return True


def load(conn, lang: str, day: str | None = None) -> dict | None:
    """Дайджест за день (или самый свежий) без сюжетов, скрытых позже в админке."""
    if day:
        row = conn.execute("SELECT * FROM digests WHERE lang = ? AND day = ?", (lang, day)).fetchone()
    else:
        row = conn.execute("SELECT * FROM digests WHERE lang = ? ORDER BY day DESC LIMIT 1", (lang,)).fetchone()
    if row is None:
        return None
    items = json.loads(row["items"])
    marks = ",".join("?" * len(items))
    visible = {r[0] for r in conn.execute(
        f"SELECT id FROM stories WHERE hidden = 0 AND id IN ({marks})", [i["id"] for i in items])}
    return {"day": row["day"], "lang": lang, "ai": bool(row["ai"]), "telegram_at": row["telegram_at"],
            "items": [i for i in items if i["id"] in visible]}


def telegram_text(digest: dict, with_texts: bool = True) -> str:
    L = config.I18N[digest["lang"]]
    lines = [f"<b>{escape(L['digest_h'])} · {date_label(digest['day'], digest['lang'])}</b>"]
    for n, item in enumerate(digest["items"], 1):
        lines.append(f"\n{n}. <a href=\"{telegram.story_url(item)}\">{escape(item['title'])}</a>")
        if with_texts and item["text"]:
            lines.append(escape(item["text"]))
    lines.append(f"\n{config.SITE_URL}{L['digest']}")
    return "\n".join(lines)


def post_telegram(conn, client: httpx.Client, now: datetime) -> bool:
    """Отправляет сегодняшний дайджест в канал один раз."""
    if not (config.DIGEST_TELEGRAM and telegram.enabled()):
        return False
    digest = load(conn, config.TELEGRAM_LANG, now.astimezone(TZ).strftime("%Y-%m-%d"))
    if digest is None or digest["telegram_at"] or len(digest["items"]) < MIN_ITEMS:
        return False
    text = telegram_text(digest, with_texts=digest["ai"])
    if len(text) > 4000:                   # предел сообщения Telegram 4096 знаков
        text = telegram_text(digest, with_texts=False)
    try:
        resp = client.post(f"{telegram.API}/bot{config.TELEGRAM_TOKEN}/sendMessage", json={
            "chat_id": config.TELEGRAM_CHANNEL, "text": text, "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True}})
    except httpx.HTTPError as exc:
        log.warning("дайджест в Telegram: %s", type(exc).__name__)
        return False
    if resp.status_code != 200:
        log.warning("дайджест в Telegram: HTTP %s", resp.status_code)
        return False
    conn.execute("UPDATE digests SET telegram_at = ? WHERE day = ? AND lang = ?",
                 (iso(now), digest["day"], digest["lang"]))
    conn.commit()
    return True


def run(conn, client: httpx.Client, now: datetime) -> dict:
    """Шаг сборщика: после часа выпуска собирает дайджесты за сегодня и отправляет русский в Telegram."""
    stats = {"digest": 0, "digest_telegram": 0}
    if now.astimezone(TZ).hour < config.DIGEST_HOUR:
        return stats
    for lang in config.LANGS:
        stats["digest"] += build(conn, client, now, lang)
    stats["digest_telegram"] = int(post_telegram(conn, client, now))
    return stats


def main() -> None:
    from . import db
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    now = datetime.now(timezone.utc)
    with db.session() as conn, httpx.Client(timeout=30) as client:
        for lang in config.LANGS:
            made = build(conn, client, now, lang, redo="--redo" in sys.argv[1:])
            digest = load(conn, lang, now.astimezone(TZ).strftime("%Y-%m-%d"))
            state = "нет (мало сюжетов за сутки)" if digest is None else \
                f"{len(digest['items'])} сюжетов, пересказы ИИ: {'да' if digest['ai'] else 'нет'}"
            print(f"{lang}: {'собран' if made else 'без изменений'}; {state}")
        print("Пересказы ИИ:", "включены" if ai_enabled() else "выключены (дайджест выходит только заголовками)")


if __name__ == "__main__":
    main()
