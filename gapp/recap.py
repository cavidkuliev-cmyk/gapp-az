"""Свои краткие пересказы сюжетов: что пишут об одном событии разные издания.

Пересказ пишет Claude (по умолчанию Haiku 5.5) по заголовкам, анонсам и началу текстов статей сюжета.
Нужен он для поиска: у страницы сюжета появляется свой уникальный текст, а не только чужие статьи.

Чтобы расходы оставались маленькими:
- пересказ пишется только для сюжетов минимум из RECAP_MIN_SOURCES изданий (страницы из одного источника
  закрыты от индексации, им пересказ не нужен);
- текст сохраняется в базе и не пишется заново; повтор только когда число изданий выросло вдвое
  (не больше RECAP_REFRESH_UNTIL источников);
- не больше RECAP_DAILY_LIMIT запросов за сутки и RECAP_PER_PASS за один обход;
- старые сюжеты дописываются только за последние RECAP_BACKFILL_DAYS дней, свежие идут первыми;
- пересказы прежней версии (короче, без своего заголовка) переписываются только у сюжетов от
  RECAP_UPGRADE_MIN_SOURCES изданий и только когда новых сюжетов в очереди нет, в пределах тех же лимитов.

Тем же запросом пишется свой заголовок сюжета (stories.recap_title, выключить: GAPP_RECAP_TITLE=0).
Он идёт в <title>, H1 и разметку страницы сюжета вместо заголовка одного издания; лишних запросов нет.

Работает, только если на сервере в .env есть ANTHROPIC_API_KEY. Выключить: GAPP_RECAP=0.

Проверка: python -m gapp.recap (состояние), python -m gapp.recap --one (написать один пересказ и показать).
"""
import logging
import re
import sys
from datetime import datetime, timedelta, timezone

import anthropic

from . import config

log = logging.getLogger("gapp.recap")

MAX_ARTICLES = 6         # сколько статей сюжета показываем модели
EXCERPT = 1200           # сколько знаков текста каждой статьи
TEXT_LIMIT = 1400        # предел длины готового пересказа
# Версия пересказа: 2 — пять-восемь предложений (что известно, кто что заявил, что дальше);
# 3 — вместе с пересказом пишется свой заголовок сюжета (stories.recap_title).
VERSION = 3

SYSTEM = {
    "ru": (
        "Ты редактор новостного агрегатора Gapp.az. Тебе дают несколько материалов разных изданий об одном "
        "событии: название издания, заголовок, анонс и начало текста. Напиши краткий пересказ события на "
        "русском языке: пять-восемь предложений, от 600 до 1200 знаков, одним абзацем. Сведи вместе, что сообщают "
        "разные издания: сначала что произошло и что известно (кто, что, где, когда, ключевые цифры), затем кто "
        "что заявил (официальные лица, стороны, их слова своими словами или короткой цитатой), в конце что будет "
        "дальше: сроки, следующие шаги, решения, но только если об этом пишут сами издания. Если материалы "
        "короткие и фактов меньше, пиши короче, но не меньше трёх предложений; не растягивай текст повторами. Если издания расходятся "
        "в цифрах или деталях, скажи об этом и назови, кто что сообщает. Не пиши о самих изданиях и их "
        "материалах: насколько они подробны, обновлялись ли, что в них чего-то нет. Пиши нейтрально: без оценок, без мнений, "
        "без прогнозов и без обращений к читателю. Используй только факты из присланных материалов, ничего не "
        "добавляй от себя. Не копируй предложения из материалов дословно, пиши своими словами. Если издания "
        "ни в чём не расходятся, ничего об этом не пиши. "
    ),
    "az": (
        "Sən Gapp.az xəbər aqreqatorunun redaktorusan. Sənə eyni hadisə haqqında müxtəlif nəşrlərin bir neçə "
        "materialı verilir: nəşrin adı, başlıq, anons və mətnin əvvəli. Hadisənin qısa xülasəsini Azərbaycan "
        "dilində yaz: beş-səkkiz cümlə, 600-1200 işarə, bir abzas. Müxtəlif nəşrlərin yazdıqlarını birləşdir: "
        "əvvəlcə nə baş verib və nə məlumdur (kim, nə, harada, nə vaxt, əsas rəqəmlər), sonra kim nə bəyan edib "
        "(rəsmi şəxslər, tərəflər, onların sözləri öz sözlərinlə və ya qısa sitatla), sonda bundan sonra nə "
        "olacaq: müddətlər, növbəti addımlar, qərarlar, amma yalnız nəşrlər bu barədə yazırsa. Materiallar qısadırsa "
        "və fakt azdırsa, daha qısa yaz, amma üç cümlədən az olmasın; mətni təkrarlarla uzatma. Nəşrlər rəqəmlərdə və ya detallarda "
        "fərqlənirsə, bunu qeyd et və kimin nə yazdığını göstər. Nəşrlərin özləri və materialları haqqında "
        "yazma: nə qədər ətraflı olduqları, yenilənib-yenilənmədikləri, nəyin olmadığı. Neytral yaz: qiymətləndirmə, fikir, proqnoz və "
        "oxucuya müraciət olmadan. Yalnız göndərilən materiallardakı faktlardan istifadə et, özündən heç nə "
        "əlavə etmə. Materiallardan cümlələri sözbəsöz köçürmə, öz sözlərinlə yaz. Nəşrlər heç nədə "
        "fərqlənmirsə, bu barədə heç nə yazma. "
    ),
}

# Формат ответа: только пересказ или свой заголовок плюс пересказ (GAPP_RECAP_TITLE).
ANSWER = {
    "ru": ("Ответ: только текст пересказа обычным текстом, без заголовка, без примечаний, без пояснений "
           "о материалах и без разметки Markdown."),
    "az": "Cavab: yalnız xülasənin sadə mətni, başlıq, qeyd, materiallar haqqında izahat və Markdown işarələri olmadan.",
}
ANSWER_TITLED = {
    "ru": ("Кроме пересказа, напиши свой заголовок события для страницы Gapp.az: одна строка, от 40 до 110 знаков, "
           "без точки в конце, без кавычек вокруг и без кликбейта. Не повторяй заголовок ни одного из материалов "
           "дословно: скажи главное своими словами, с ключевым фактом, местом или цифрой. Только факты из "
           "материалов. Ответ строго из двух строк, обычным текстом, без примечаний и без разметки Markdown:\n"
           "ЗАГОЛОВОК: текст заголовка\nТЕКСТ: текст пересказа"),
    "az": ("Xülasədən əlavə, Gapp.az səhifəsi üçün hadisənin öz başlığını yaz: bir sətir, 40-110 işarə, sonda nöqtə "
           "olmadan, dırnaqsız və klikbeytsiz. Materialların heç birinin başlığını sözbəsöz təkrarlama: əsas olanı "
           "öz sözlərinlə, əsas fakt, yer və ya rəqəmlə ifadə et. Yalnız materiallardakı faktlar. Cavab məhz iki "
           "sətirdən ibarət olsun, sadə mətnlə, qeydsiz və Markdown işarələri olmadan:\n"
           "BAŞLIQ: başlığın mətni\nMƏTN: xülasənin mətni"),
}
SYSTEM_TITLED = {lang: SYSTEM[lang] + ANSWER_TITLED[lang] for lang in SYSTEM}
SYSTEM = {lang: SYSTEM[lang] + ANSWER[lang] for lang in SYSTEM}
TITLE_MIN, TITLE_MAX = 25, 130


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def enabled() -> bool:
    return bool(config.RECAP_ON and config.ANTHROPIC_API_KEY)


def _excerpt(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    return cut[:cut.rfind(" ")] + "…" if " " in cut else cut + "…"


def load_articles(conn, story_id: int) -> list:
    """По одной статье от каждого издания, сначала самые подробные."""
    rows = conn.execute(
        "SELECT a.title, a.summary, a.body, COALESCE(NULLIF(s.title, ''), s.name) AS source_name "
        "FROM articles a JOIN sources s ON s.id = a.source_id WHERE a.story_id = ? "
        "ORDER BY length(a.body) + length(a.summary) DESC, a.published_at", (story_id,)).fetchall()
    seen, picked = set(), []
    for row in rows:
        if row["source_name"] in seen:
            continue
        seen.add(row["source_name"])
        picked.append(row)
        if len(picked) == MAX_ARTICLES:
            break
    return picked


def build_prompt(articles) -> str:
    parts = []
    for n, a in enumerate(articles, 1):
        lines = [f"Материал {n}", f"Издание: {a['source_name']}", f"Заголовок: {a['title']}"]
        if a["summary"]:
            lines.append(f"Анонс: {_excerpt(a['summary'], 400)}")
        if a["body"]:
            lines.append(f"Текст: {_excerpt(a['body'], EXCERPT)}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


# Служебные приписки модели («--- Примечание: ...», «**Qeyd:** ...»): всё начиная с них отрезаем.
TAIL = re.compile(r"\s*(?:-{3,}|\*{0,2}(?:Примечание|Замечание|Комментарий|Qeyd|Note)\s*:).*$",
                  re.IGNORECASE | re.DOTALL)
# Предложения о самих материалах, а не о событии: «новость на момент публикации обновлялась»,
# «издания сообщают только о факте ..., без подробностей».
META_SENTENCE = re.compile(
    r"(на момент публикации|обновлял[аи]?с[ья]|без подробностей|подробности не (приводятся|сообщаются)|"
    r"dərc (zamanı|anında)|yenilənirdi|yenilənib|təfərrüat(lar)? verilməyib|ətraflı məlumat verilmir)", re.IGNORECASE)
META_SUBJECT = re.compile(r"(новост|издани|материал|сообщают|пишут|nəşr|xəbər|material)", re.IGNORECASE)


def clean(text: str) -> str:
    text = TAIL.sub("", text)
    text = re.sub(r"[*_#`]+", "", text)                 # разметка Markdown
    text = " ".join(text.split()).strip().strip('"«»').strip()
    parts = re.split(r"(?<=[.!?…])\s+", text)
    kept = [p for n, p in enumerate(parts) if n == 0 or not (META_SENTENCE.search(p) and META_SUBJECT.search(p))]
    text = " ".join(kept)
    if len(text) > TEXT_LIMIT:
        cut = text[:TEXT_LIMIT]
        end = cut.rfind(". ")
        text = cut[:end + 1] if end > 200 else cut
    return text


_rechecked = False


def recheck_stored(conn) -> None:
    """Раз за процесс прогоняет сохранённые пересказы через clean(): приписки, появившиеся до исправления
    чистки, убираются без нового запроса к модели. Слишком короткий остаток пишется заново."""
    global _rechecked
    if _rechecked:
        return
    for row in conn.execute("SELECT id, recap FROM stories WHERE recap != ''").fetchall():
        text = clean(row["recap"])
        if text == row["recap"]:
            continue
        if len(text) >= 80:
            conn.execute("UPDATE stories SET recap = ? WHERE id = ?", (text, row["id"]))
        else:
            conn.execute("UPDATE stories SET recap_at = '' WHERE id = ?", (row["id"],))
    conn.commit()
    _rechecked = True


FIELD = re.compile(r"^\s*[*_#]*\s*(ЗАГОЛОВОК|ТЕКСТ|BAŞLIQ|BAŞLİQ|MƏTN|HEADLINE|TEXT)\s*[*_]*\s*:\s*[*_]*\s*(.*)$",
                   re.IGNORECASE)
_TITLE_KEYS = {"ЗАГОЛОВОК", "BAŞLIQ", "BAŞLİQ", "HEADLINE"}


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def clean_title(value: str, source_titles=()) -> str:
    """Свой заголовок или пустая строка: слишком короткий, длинный или совпавший с заголовком издания не берём."""
    value = re.sub(r"[*_#`]+", "", value)
    value = " ".join(value.split()).strip().strip('"«»“”').strip().rstrip(".").strip()
    if not (TITLE_MIN <= len(value) <= TITLE_MAX):
        return ""
    if _norm(value) in {_norm(t) for t in source_titles}:
        return ""
    return value


def parse(reply: str, source_titles=()) -> tuple[str, str]:
    """(заголовок, текст) из ответа модели. Без полей весь ответ считается текстом пересказа без заголовка."""
    fields, current = {}, None
    for line in reply.splitlines():
        m = FIELD.match(line)
        if m:
            current = "title" if m.group(1).upper() in _TITLE_KEYS else "text"
            fields[current] = m.group(2)
        elif current == "text" and line.strip():
            fields["text"] += " " + line
    if "text" not in fields:
        return "", clean(reply)
    return clean_title(fields.get("title", ""), source_titles), clean(fields["text"])


def write_one(client: anthropic.Anthropic, articles, lang: str) -> tuple[str, str]:
    """(свой заголовок, текст пересказа); пустые строки, если модель их не дала. Ошибки API пробрасываются наверх."""
    system = SYSTEM_TITLED if config.RECAP_TITLE else SYSTEM
    response = client.messages.create(
        model=config.RECAP_MODEL,
        max_tokens=4000,
        system=system.get(lang, system["ru"]),
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": build_prompt(articles)}],
    )
    if response.stop_reason != "end_turn":
        log.warning("пересказ не получен: stop_reason=%s", response.stop_reason)
        return "", ""
    reply = "".join(b.text for b in response.content if b.type == "text")
    title, text = parse(reply, [a["title"] for a in articles])
    if len(text) < 80:
        return "", ""
    return (title if config.RECAP_TITLE else ""), text


def pending(conn, now: datetime) -> list:
    """Сюжеты, которым нужен пересказ: новые первыми, затем те, где изданий стало вдвое больше."""
    since = iso(now - timedelta(days=config.RECAP_BACKFILL_DAYS))
    return conn.execute(
        "SELECT id, lang, source_count FROM stories "
        "WHERE hidden = 0 AND source_count >= ? AND last_at >= ? AND ("
        "  recap_at = '' OR (recap_sources < ? AND source_count >= recap_sources * 2)) "
        "ORDER BY (recap_at = '') DESC, last_at DESC LIMIT 500",
        (config.RECAP_MIN_SOURCES, since, config.RECAP_REFRESH_UNTIL)).fetchall()


def upgradable(conn, now: datetime) -> list:
    """Крупные сюжеты с пересказом прежней версии (короче или без своего заголовка), самые крупные первыми. Берутся, только когда
    новых сюжетов в очереди нет, поэтому новым пересказам не мешают и лимиты не превышают."""
    if config.RECAP_UPGRADE_MIN_SOURCES <= 0:
        return []
    since = iso(now - timedelta(days=config.RECAP_BACKFILL_DAYS))
    return conn.execute(
        "SELECT id, lang, source_count FROM stories "
        "WHERE hidden = 0 AND source_count >= ? AND last_at >= ? AND recap_at != '' AND recap_v < ? "
        "ORDER BY source_count DESC, last_at DESC LIMIT 500",
        (max(config.RECAP_MIN_SOURCES, config.RECAP_UPGRADE_MIN_SOURCES), since, VERSION)).fetchall()


def used_today(conn, now: datetime) -> int:
    return conn.execute("SELECT COUNT(*) FROM stories WHERE recap_at >= ?",
                        (iso(now - timedelta(hours=24)),)).fetchone()[0]


def run(conn, now: datetime, client: anthropic.Anthropic | None = None) -> dict:
    """Шаг сборщика: дописывает пересказы в пределах лимитов."""
    stats = {"recap": 0, "recap_failed": 0}
    if not enabled():
        return stats
    recheck_stored(conn)
    budget = min(config.RECAP_PER_PASS, config.RECAP_DAILY_LIMIT - used_today(conn, now))
    if budget <= 0:
        return stats
    todo = pending(conn, now)[:budget] or upgradable(conn, now)[:budget]
    if not todo:
        return stats
    client = client or anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, max_retries=2, timeout=90)
    for row in todo:
        articles = load_articles(conn, row["id"])
        try:
            title, text = write_one(client, articles, row["lang"])
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            log.warning("пересказы: ключ ANTHROPIC_API_KEY не принят, проверьте его в .env")
            break
        except anthropic.RateLimitError:
            log.warning("пересказы: лимит запросов API, продолжим в следующий обход")
            break
        except anthropic.APIConnectionError:
            log.warning("пересказы: нет связи с Claude API")
            break
        except anthropic.APIStatusError as exc:
            # Сбой API или пустой баланс: сюжет не помечаем, попробуем в следующий обход.
            log.warning("пересказы: Claude API ответил HTTP %s (%s)", exc.status_code, exc.message[:200])
            break
        # Время ставим и при неудаче, чтобы не платить за один сюжет бесконечно. Прежний текст не стираем.
        # Прежний свой заголовок тоже не стираем, если новый не получился.
        if text:
            conn.execute("UPDATE stories SET recap = ?, recap_title = CASE WHEN ? != '' THEN ? ELSE recap_title END, "
                         "recap_at = ?, recap_sources = ?, recap_v = ? WHERE id = ?",
                         (text, title, title, iso(now), row["source_count"], VERSION, row["id"]))
            stats["recap"] += 1
        else:
            conn.execute("UPDATE stories SET recap_at = ?, recap_sources = ?, recap_v = ? WHERE id = ?",
                         (iso(now), row["source_count"], VERSION, row["id"]))
            stats["recap_failed"] += 1
        conn.commit()
    return stats


def main() -> None:
    from . import db
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    now = datetime.now(timezone.utc)
    with db.session() as conn:
        if "--one" in sys.argv[1:]:
            if not config.ANTHROPIC_API_KEY:
                print("Ключа ANTHROPIC_API_KEY нет в .env: пересказы выключены.")
                return
            todo = pending(conn, now) or upgradable(conn, now)
            if not todo:
                print("Нет сюжетов, которым нужен пересказ.")
                return
            old = (config.RECAP_PER_PASS, config.RECAP_ON)
            config.RECAP_PER_PASS, config.RECAP_ON = 1, True
            try:
                stats = run(conn, now)
            finally:
                config.RECAP_PER_PASS, config.RECAP_ON = old
            story = conn.execute("SELECT title, recap, recap_title FROM stories WHERE id = ?",
                                 (todo[0]["id"],)).fetchone()
            print(f"Сюжет: {story['title']}")
            if story["recap_title"]:
                print(f"Свой заголовок: {story['recap_title']}")
            print(f"Пересказ: {story['recap'] or '(не получен, см. сообщения выше)'}")
            print(stats)
            return
        total, done = conn.execute(
            "SELECT COUNT(*), SUM(recap != '') FROM stories WHERE hidden = 0 AND source_count >= ?",
            (config.RECAP_MIN_SOURCES,)).fetchone()
        print("Пересказы:", "включены" if enabled() else
              "выключены (нет ANTHROPIC_API_KEY в .env)" if not config.ANTHROPIC_API_KEY else "выключены (GAPP_RECAP=0)")
        print(f"Модель: {config.RECAP_MODEL}")
        print(f"С пересказом: {done or 0} из {total} сюжетов от {config.RECAP_MIN_SOURCES} изданий")
        print(f"Запросов за сутки: {used_today(conn, now)} из {config.RECAP_DAILY_LIMIT}")
        print(f"Ждут пересказа: {len(pending(conn, now))}")
        titled = conn.execute("SELECT COUNT(*) FROM stories WHERE hidden = 0 AND recap_title != ''").fetchone()[0]
        print("Свой заголовок:", "пишется" if config.RECAP_TITLE else "выключен (GAPP_RECAP_TITLE=0)",
              f"· уже есть у {titled} сюжетов")
        print(f"Ждут нового пересказа с заголовком (от {config.RECAP_UPGRADE_MIN_SOURCES} изданий): "
              f"{len(upgradable(conn, now))}")


if __name__ == "__main__":
    main()
