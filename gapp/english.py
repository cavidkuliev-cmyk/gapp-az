"""Короткие новости на английском для иностранцев: раздел /en.

Берутся крупные сюжеты последних суток (не меньше EN_MIN_SOURCES изданий) из русской и азербайджанской
лент, самые обсуждаемые первыми. По каждому Claude (по умолчанию Haiku 5.5) пишет английский заголовок и
короткий текст в 2–4 предложения по заголовкам, анонсам и началу статей. Модель видит заголовки уже
опубликованных английских новостей и отвечает DUPLICATE, если это то же событие (например, из другой
языковой ленты), или SKIP, если это не новость (гороскоп, реклама).

Каждый сюжет обрабатывается один раз, результат (и отказ) хранится в таблице en_news.
Не больше EN_DAILY_LIMIT запросов за сутки и EN_PER_PASS за обход.

Работает, только если на сервере в .env есть ANTHROPIC_API_KEY. Выключить: GAPP_EN=0.
Проверка: python -m gapp.english (состояние), python -m gapp.english --one (написать одну и показать).
"""
import logging
import re
import sys
from datetime import datetime, timedelta, timezone

import anthropic

from . import config, recap
from .textutil import slugify

log = logging.getLogger("gapp.english")

MAX_ARTICLES = 5
TEXT_LIMIT = 800
KNOWN_LIMIT = 60          # сколько последних английских заголовков показываем модели для поиска повторов

SYSTEM = (
    "You are an editor at Gapp.az, an aggregator of Azerbaijani news. Your readers are foreigners: diplomats, "
    "expats, investors, journalists and tourists who do not read Russian or Azerbaijani. You receive several "
    "reports in Russian or Azerbaijani about one event: outlet name, headline, lead and the start of the text.\n\n"
    "Write a short news item in English:\n"
    "- HEADLINE: a clear factual English news headline, 50 to 100 characters, no clickbait, no quotes around it.\n"
    "- TEXT: 2 to 4 sentences, 250 to 550 characters, one paragraph. Who, what, where, when and key figures. "
    "Briefly explain local names a foreigner may not know (for example \"the Milli Majlis, Azerbaijan's "
    "parliament\" or \"ASAN Xidmet public service centres\"). Convert amounts in manats only if the reports "
    "give the conversion; otherwise write \"AZN\". Use common English spellings of names and places "
    "(Baku, Ganja, Ilham Aliyev).\n\n"
    "Rules: use only facts from the reports, add nothing yourself. Neutral tone: no opinions, no forecasts, "
    "no addressing the reader. Do not mention the outlets or the reports themselves. Write in your own words, "
    "do not translate sentences word for word.\n\n"
    "If the event is the same as one of the already published English headlines listed by the user, answer "
    "with the single word DUPLICATE. If the material is not news (horoscope, advertisement, quiz, recipe, "
    "exchange-rate table), answer with the single word SKIP.\n\n"
    "Answer format, plain text without Markdown:\nHEADLINE: ...\nTEXT: ..."
)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def enabled() -> bool:
    return bool(config.EN_ON and config.ANTHROPIC_API_KEY)


def known_titles(conn, now: datetime) -> list[str]:
    return [r["title"] for r in conn.execute(
        "SELECT title FROM en_news WHERE status = 'ok' AND created_at >= ? ORDER BY created_at DESC LIMIT ?",
        (iso(now - timedelta(hours=36)), KNOWN_LIMIT))]


def build_prompt(story, articles, known: list[str]) -> str:
    parts = []
    if known:
        parts.append("Already published in English:\n" + "\n".join(f"- {t}" for t in known))
    else:
        parts.append("Already published in English: none")
    if story["recap"]:
        parts.append(f"Gapp.az summary of the event: {story['recap']}")
    parts.append("Reports:\n\n" + recap.build_prompt(articles))
    return "\n\n".join(parts)


FIELD = re.compile(r"^\s*\**\s*(HEADLINE|TEXT)\s*\**\s*:\s*\**\s*(.*)$", re.IGNORECASE)
NON_LATIN = re.compile(r"[А-Яа-яЁё]")


def _clean(value: str) -> str:
    value = re.sub(r"[*_#`]+", "", value)
    return " ".join(value.split()).strip().strip('"«»“”').strip()


def parse(reply: str) -> tuple[str, str, str]:
    """(status, title, text): ok с заголовком и текстом, dup, skip или failed."""
    head = reply.strip().strip("*. ").upper()
    if head.startswith("DUPLICATE"):
        return "dup", "", ""
    if head.startswith("SKIP"):
        return "skip", "", ""
    fields, current = {}, None
    for line in reply.splitlines():
        m = FIELD.match(line)
        if m:
            current = m.group(1).upper()
            fields[current] = m.group(2)
        elif current == "TEXT" and line.strip():
            fields["TEXT"] += " " + line
    title, text = _clean(fields.get("HEADLINE", "")), recap.clean(fields.get("TEXT", ""))
    if len(text) > TEXT_LIMIT:
        cut = text[:TEXT_LIMIT]
        text = cut[:cut.rfind(". ") + 1] if cut.rfind(". ") > 200 else cut
    if not (15 <= len(title) <= 160 and len(text) >= 100) or NON_LATIN.search(title + text):
        return "failed", "", ""
    return "ok", title, text


def write_one(client, story, articles, known) -> tuple[str, str, str]:
    response = client.messages.create(
        model=config.EN_MODEL,
        max_tokens=2000,
        system=SYSTEM,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": build_prompt(story, articles, known)}],
    )
    if response.stop_reason != "end_turn":
        log.warning("английская новость не получена: stop_reason=%s", response.stop_reason)
        return "failed", "", ""
    return parse("".join(b.text for b in response.content if b.type == "text"))


def pending(conn, now: datetime) -> list:
    return conn.execute(
        "SELECT s.* FROM stories s LEFT JOIN en_news e ON e.story_id = s.id "
        "WHERE e.id IS NULL AND s.hidden = 0 AND s.source_count >= ? AND s.first_at >= ? "
        "ORDER BY s.source_count DESC, s.last_at DESC LIMIT 100",
        (config.EN_MIN_SOURCES, iso(now - timedelta(hours=config.EN_WINDOW_HOURS)))).fetchall()


def used_today(conn, now: datetime) -> int:
    return conn.execute("SELECT COUNT(*) FROM en_news WHERE created_at >= ?",
                        (iso(now - timedelta(hours=24)),)).fetchone()[0]


def run(conn, now: datetime, client=None) -> dict:
    """Шаг сборщика: пишет английские новости в пределах лимитов."""
    stats = {"en": 0, "en_skipped": 0}
    if not enabled():
        return stats
    budget = min(config.EN_PER_PASS, config.EN_DAILY_LIMIT - used_today(conn, now))
    if budget <= 0:
        return stats
    todo = pending(conn, now)[:budget]
    if not todo:
        return stats
    client = client or anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, max_retries=2, timeout=90)
    for story in todo:
        articles = recap.load_articles(conn, story["id"])[:MAX_ARTICLES]
        try:
            status, title, text = write_one(client, story, articles, known_titles(conn, now))
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            log.warning("английские новости: ключ ANTHROPIC_API_KEY не принят, проверьте его в .env")
            break
        except anthropic.RateLimitError:
            log.warning("английские новости: лимит запросов API, продолжим в следующий обход")
            break
        except anthropic.APIConnectionError:
            log.warning("английские новости: нет связи с Claude API")
            break
        except anthropic.APIStatusError as exc:
            log.warning("английские новости: Claude API ответил HTTP %s (%s)", exc.status_code, exc.message[:200])
            break
        conn.execute(
            "INSERT INTO en_news(story_id, status, slug, title, text, created_at) VALUES(?, ?, ?, ?, ?, ?)",
            (story["id"], status, slugify(title) if title else "", title, text, iso(now)))
        conn.commit()
        stats["en" if status == "ok" else "en_skipped"] += 1
    return stats


def main() -> None:
    from . import db
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    now = datetime.now(timezone.utc)
    with db.session() as conn:
        if "--one" in sys.argv[1:]:
            if not config.ANTHROPIC_API_KEY:
                print("Ключа ANTHROPIC_API_KEY нет в .env: английские новости выключены.")
                return
            todo = pending(conn, now)
            if not todo:
                print("Нет сюжетов для английского раздела.")
                return
            old = (config.EN_PER_PASS, config.EN_ON)
            config.EN_PER_PASS, config.EN_ON = 1, True
            try:
                stats = run(conn, now)
            finally:
                config.EN_PER_PASS, config.EN_ON = old
            row = conn.execute("SELECT * FROM en_news WHERE story_id = ?", (todo[0]["id"],)).fetchone()
            print(f"Сюжет: {todo[0]['title']}")
            if row:
                print(f"Итог: {row['status']}\n{row['title']}\n{row['text']}")
            print(stats)
            return
        counts = dict(conn.execute("SELECT status, COUNT(*) FROM en_news GROUP BY status").fetchall())
        print("Английские новости:", "включены" if enabled() else
              "выключены (нет ANTHROPIC_API_KEY в .env)" if not config.ANTHROPIC_API_KEY else "выключены (GAPP_EN=0)")
        print(f"Модель: {config.EN_MODEL}")
        print(f"Опубликовано: {counts.get('ok', 0)}, повторы: {counts.get('dup', 0)}, "
              f"не новости: {counts.get('skip', 0)}, не вышло: {counts.get('failed', 0)}")
        print(f"Запросов за сутки: {used_today(conn, now)} из {config.EN_DAILY_LIMIT}")
        print(f"Ждут: {len(pending(conn, now))}")


if __name__ == "__main__":
    main()
