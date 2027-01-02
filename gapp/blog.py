"""Блоги Gapp.az (/blog/avto — авто, /blog/kiber — кибербезопасность, и то же под /az/): материалы на русском и
азербайджанском по зарубежным источникам (язык источника — поле lang в blogs.yaml, по умолчанию en).
Тема каждого блога (о чём писать, что пропускать) — в TOPICS.

Источники в blogs.yaml, двух видов:
- retell: крупные автоиздания (Motor1, Autocar...). Их статьи защищены авторским правом, поэтому Claude
  (по умолчанию Haiku 5.5) пишет короткий пересказ своими словами, 3–5 предложений, со ссылкой на оригинал.
  Фото и видео оригинала показываются по ссылке (решение Javid 2026-12-30), выключить: GAPP_BLOG_MEDIA=0.
- press: пресс-центры автопроизводителей. Пресс-релизы выпускают для перепубликации в СМИ, поэтому они
  переводятся целиком, с официальными фото и видео (по ссылке, на наш сервер ничего не скачивается).

Каждые BLOG_POLL_MINUTES минут читаются ленты, новые статьи (не старше BLOG_MAX_AGE_HOURS) ждут в таблице
blog_posts. Каждый обход сборщика обрабатывается до BLOG_PER_PASS статей, не больше BLOG_HOURLY_LIMIT за час
и BLOG_DAILY_LIMIT за сутки. Пресс-релизы идут первыми, затем издания по очереди, чтобы в блоге не было
одного Motor1. Модель видит заголовки уже вышедших материалов и отвечает DUPLICATE, если это та же новость
из другого издания, или SKIP, если статья не про автомобили (реклама, подборка скидок, подкаст).

Работает, только если на сервере в .env есть ANTHROPIC_API_KEY. Выключить: GAPP_BLOG=0.
Проверка: python -m gapp.blog (состояние), --check (ленты), --one (написать один материал и показать),
--hide ID (скрыть материал с сайта).
"""
import calendar
import json
import logging
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import anthropic
import feedparser
import httpx
import yaml

from . import config, scrape
from .textutil import clean_text, slugify

log = logging.getLogger("gapp.blog")

KINDS = ("retell", "press")
INPUT_LIMIT = {"retell": 6000, "press": 12000}     # сколько знаков оригинала отдаём модели
MAX_TOKENS = {"retell": 3000, "press": 16000}
MIN_TEXT = {"retell": 150, "press": 200}
SHORT_FEED_TEXT = 500           # если в ленте меньше текста, читаем страницу статьи (с учётом robots.txt)
KNOWN_LIMIT = 150          # заголовков за 48 часов для поиска повторов: при 40 в сутки это все
MAX_PAGE_BYTES = 5_000_000
MEDIA_LIMIT = 12             # фото и видео оригинала на странице материала
BACKFILL_PER_PASS = 2

# Тема каждого блога: о чём он, какие статьи пропускать, как писать имена и цифры.
TOPICS = {
    "avto": {
        "blog": "the car blog",
        "outlet": "a car magazine",
        "names": "Keep car model names, trim levels and company names in Latin script as in the original "
                 "(Toyota Land Cruiser, BMW iX3).",
        "skip": "If it is not news about cars, the car industry, motorsport or road transport technology, or it is "
                "an advertisement, a sponsored post, a deal or discount roundup, a shopping or buying guide, a quiz, "
                "or a podcast or video with no text, answer with the single word SKIP.",
        "facts": "what happened or what was shown, and the key facts and figures (power, range, battery, price, "
                 "dates, markets). Give power in horsepower (л.с. in Russian, a.g. in Azerbaijani) and distances and "
                 "speeds in kilometres; if the article gives only miles, convert (1 mile = 1.609 km) and round. Keep "
                 "prices in the original currency.",
        "extra": "",
    },
    "kiber": {
        "blog": "the cybersecurity blog",
        "outlet": "a cybersecurity news site",
        "names": "Keep the names of companies, products, software, malware and hacker groups in Latin script as in "
                 "the original (Microsoft, Chrome, LockBit), and CVE numbers as they are.",
        "skip": "If it is not news about cybersecurity (attacks, data breaches, vulnerabilities and patches, "
                "ransomware, fraud and scams online, arrests and court cases of hackers, laws and state policy on "
                "cybersecurity), or it is an advertisement, a sponsored post, a webinar or event announcement, a "
                "product review or promotion of a security vendor, a job post, a quiz, or a podcast or video with no "
                "text, answer with the single word SKIP.",
        "facts": "who was attacked or what was found, who is behind it if known, what it means for ordinary users "
                 "and what they should do (update, change a password), and key facts and figures (number of victims "
                 "or records, dates, ransom amounts).",
        "extra": "\n\nSafety rules for this topic: describe attacks and vulnerabilities only at the level of a news "
                 "report. Never give technical details that would help repeat an attack: no exploit code, commands, "
                 "step-by-step methods, malicious links, domains or IP addresses, passwords or leaked data. When "
                 "hackers or a ransomware group claim an attack and the victim has not confirmed it, say that it is "
                 "their claim. Do not name private individuals whose data leaked; companies and officials may be named.",
    },
}

LANG_NAMES = {"en": "English", "ru": "Russian", "de": "German", "tr": "Turkish", "fr": "French"}


def system_prompt(blog: str, kind: str, lang: str = "en") -> str:
    t = TOPICS.get(blog, TOPICS["avto"])
    common = (
        "Write in two languages: Russian, and Azerbaijani (literary Azerbaijani in Latin script, as Azerbaijani "
        f"news sites write it). {t['names']} Neutral tone: no opinions of your own, no addressing the reader, "
        "no exclamation marks.\n\n"
        "If the article is the same news as one of the already published headlines listed by the user, answer with "
        f"the single word DUPLICATE. {t['skip']}{t['extra']}\n\n"
    )
    if kind == "press":
        return (
            f"You translate press releases for {t['blog']} on Gapp.az, a news site for readers in Azerbaijan. Press "
            "releases are published for the media to reprint, so translate the release in full.\n\n"
            + common +
            "HEADLINE: the translated title of the release.\n"
            "TEXT: the full, accurate translation of the release. Keep every fact, figure, name and quote (translate "
            "quotes and keep who said them). Add nothing, change nothing, no opinions. Leave out only: media contact "
            "details, the standard \"About the company\" section, disclaimers and footnotes, lists of links, "
            "hashtags. Keep the units of the original. Keep the paragraphs: one paragraph per line, with an empty "
            "line between paragraphs. Do not use Markdown, bullets may stay as separate paragraphs.\n\n"
            "Answer format:\n"
            "HEADLINE_RU: ...\nTEXT_RU:\n...\nHEADLINE_AZ: ...\nTEXT_AZ:\n..."
        )
    language = LANG_NAMES.get(lang, "English")
    same = (" The article is in Russian: the Russian text must still be your own short retelling, not a copy of "
            "its sentences." if lang == "ru" else "")
    return (
        f"You are an editor of {t['blog']} on Gapp.az, a news site for readers in Azerbaijan. You receive an "
        f"article in {language} from {t['outlet']}: headline and text. Retell its news briefly.\n\n"
        + common +
        "HEADLINE: a factual headline, 40 to 110 characters, no clickbait, no quotes around it.\n"
        f"TEXT: one paragraph of 3 to 5 sentences, 350 to 750 characters: {t['facts']}\n\n"
        "Rules: write entirely in your own words. Do not translate the article's sentences, do not quote it and "
        "do not follow its structure: this is a short retelling, not a translation." + same + " Use only facts "
        "from the article, add nothing yourself. Do not mention the magazine or the article itself.\n\n"
        "Answer format, plain text without Markdown:\n"
        "HEADLINE_RU: ...\nTEXT_RU: ...\nHEADLINE_AZ: ...\nTEXT_AZ: ..."
    )


SYSTEM = {kind: system_prompt("avto", kind) for kind in KINDS}   # для совместимости: промпты автоблога


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def enabled() -> bool:
    return bool(config.BLOG_ON and config.ANTHROPIC_API_KEY)


def load_sources(path=None) -> list[dict]:
    """Источники из blogs.yaml: [{"blog", "kind", "name", "feed", "lang"}], только активные и известных блогов."""
    path = path or config.BLOGS_PATH
    try:
        with open(path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except FileNotFoundError:
        return []
    out = []
    for blog, kinds in data.items():
        if blog not in config.BLOGS or not isinstance(kinds, dict):
            continue
        for kind in KINDS:
            for src in kinds.get(kind) or []:
                if src.get("feed") and src.get("name") and src.get("active", True):
                    out.append({"blog": blog, "kind": kind, "name": str(src["name"]), "feed": str(src["feed"]),
                                "lang": str(src.get("lang") or "en")})
    return out


# --- чтение лент ---

def _entry_time(entry, now: datetime) -> datetime:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return now
    return min(datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc), now)


def _entry_html(entry) -> str:
    """Самое длинное поле с текстом: content:encoded или description."""
    values = [c.get("value", "") for c in entry.get("content") or []] + [entry.get("summary", "")]
    return max(values, key=len) if values else ""


def _entry_image(entry, html: str, url: str) -> str:
    for key in ("media_content", "media_thumbnail"):
        for item in entry.get(key) or []:
            if item.get("url") and not scrape.is_junk_media(item["url"]):
                return item["url"]
    for link in entry.get("links") or []:
        if link.get("rel") == "enclosure" and str(link.get("type", "")).startswith("image") and link.get("href"):
            return link["href"]
    for item in scrape.feed_media(html, url):
        if item["type"] == "image" and not scrape.is_junk_media(item["url"]):
            return item["url"]
    return ""


def parse_feed(body: bytes, src: dict, now: datetime) -> list[dict]:
    out = []
    for entry in feedparser.parse(body).entries:
        url, title = (entry.get("link") or "").strip(), clean_text(entry.get("title") or "")
        if not url.startswith("http") or not title:
            continue
        html = _entry_html(entry)
        text = scrape.feed_body(html) or clean_text(re.sub(r"<[^>]+>", " ", html))
        out.append({
            "blog": src["blog"], "kind": src["kind"], "source": src["name"], "lang": src.get("lang", "en"),
            "url": url, "title": title,
            "text": text, "published": _entry_time(entry, now),
            "image": _entry_image(entry, html, url) if src["kind"] == "press" else "",
        })
    return out


def poll_due(conn, now: datetime) -> bool:
    row = conn.execute("SELECT value FROM meta WHERE key = 'blog_polled'").fetchone()
    return not row or row["value"] <= iso(now - timedelta(minutes=config.BLOG_POLL_MINUTES))


def poll(conn, client, now: datetime, sources=None) -> int:
    """Читает ленты блогов и ставит новые статьи в очередь. Возвращает, сколько добавлено."""
    added, since = 0, now - timedelta(hours=config.BLOG_MAX_AGE_HOURS)
    for src in sources if sources is not None else load_sources():
        try:
            resp = client.get(src["feed"])
        except httpx.HTTPError as exc:
            log.warning("блог: лента %s не открылась (%s)", src["name"], type(exc).__name__)
            continue
        if resp.status_code != 200 or len(resp.content) > MAX_PAGE_BYTES:
            log.warning("блог: лента %s ответила HTTP %s", src["name"], resp.status_code)
            continue
        for item in parse_feed(resp.content, src, now):
            if item["published"] < since:
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO blog_posts(blog, kind, source, lang, url, orig_title, orig_text, image, "
                "published_at, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (item["blog"], item["kind"], item["source"], item["lang"], item["url"], item["title"], item["text"][:30000],
                 item["image"], iso(item["published"]), iso(now)))
            added += cur.rowcount
    conn.execute("INSERT INTO meta(key, value) VALUES('blog_polled', ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (iso(now),))
    conn.execute("UPDATE blog_posts SET status = 'old' WHERE status = '' AND published_at < ?", (iso(since),))
    conn.commit()
    return added


def collect_media(media: list[dict], lead: str = "") -> list[dict]:
    """Фото и видео оригинала, только адреса (на наш сервер ничего не скачивается): без значков и рекламы,
    одно фото в нескольких размерах один раз, главное фото первым."""
    items = [m for m in media if m.get("url") and (m.get("type") == "video" or not scrape.is_junk_media(m["url"]))]
    if lead and not scrape.is_junk_media(lead) and not any(m.get("type") == "image" for m in items):
        items.insert(0, {"type": "image", "url": lead})
    return scrape.dedupe_images(items)[:MEDIA_LIMIT]


def fetch_page(client, robots, url: str) -> tuple[str, list[dict]] | None:
    """(текст, фото и видео) со страницы оригинала. Страница читается, только если её разрешает robots.txt."""
    if client is None or (robots and not robots.allowed(url)):
        return None
    try:
        resp = client.get(url)
    except httpx.HTTPError:
        return None
    finally:
        time.sleep(1)
    if resp.status_code != 200 or len(resp.content) > MAX_PAGE_BYTES:
        return None
    body, media = scrape.article_content(resp.text, url)
    return body, collect_media(media, scrape.article_meta(resp.text).get("image") or "")


def page_text(client, robots, row) -> tuple[str, list[dict], bool]:
    """(текст для модели, фото и видео, читали ли страницу). Страницу читаем, если в ленте мало текста или
    нужны фото и видео оригинала (GAPP_BLOG_MEDIA, у пресс-релизов всегда)."""
    feed_media = [{"type": "image", "url": row["image"]}] if row["image"] else []
    need_media = config.BLOG_MEDIA or row["kind"] == "press"
    if len(row["orig_text"]) >= SHORT_FEED_TEXT and not need_media:
        return row["orig_text"], feed_media, False
    page = fetch_page(client, robots, row["url"])
    if page is None:
        return row["orig_text"], feed_media, False
    body, media = page
    if row["image"] and not any(m["type"] == "image" for m in media):
        media = feed_media + media
    return (body if len(body) > len(row["orig_text"]) else row["orig_text"]), media, True


def lead_image(media: list[dict]) -> str:
    return next((m["url"] for m in media if m["type"] == "image"), "")


def backfill_media(conn, client, robots, limit: int) -> int:
    """Фото и видео для материалов, вышедших до того, как их стали брать."""
    if not config.BLOG_MEDIA or client is None:
        return 0
    done = 0
    for row in conn.execute("SELECT id, url FROM blog_posts WHERE status = 'ok' AND media_done = 0 "
                            "ORDER BY done_at DESC LIMIT ?", (limit,)).fetchall():
        page = fetch_page(client, robots, row["url"])
        media = page[1] if page else []
        conn.execute("UPDATE blog_posts SET media = ?, media_done = 1, "
                     "image = CASE WHEN image = '' THEN ? ELSE image END WHERE id = ?",
                     (json.dumps(media, ensure_ascii=False), lead_image(media), row["id"]))
        done += bool(media)
    conn.commit()
    return done


# --- запросы к модели ---

def known_titles(conn, blog: str, now: datetime) -> list[str]:
    return [r["title_ru"] for r in conn.execute(
        "SELECT title_ru FROM blog_posts WHERE blog = ? AND status = 'ok' AND done_at >= ? "
        "ORDER BY done_at DESC LIMIT ?", (blog, iso(now - timedelta(hours=48)), KNOWN_LIMIT))]


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    return cut[:cut.rfind("\n")] if cut.rfind("\n") > limit // 2 else cut


def build_prompt(row, text: str, known: list[str]) -> str:
    parts = ["Already published headlines:\n" + ("\n".join(f"- {t}" for t in known) if known else "none")]
    if row["blog"] == "avto":
        who = "Carmaker" if row["kind"] == "press" else "Magazine"
    else:
        who = "Company" if row["kind"] == "press" else "Outlet"
    parts.append(f"{who}: {row['source']}\nHeadline: {row['orig_title']}\n\nText:\n{_cut(text, INPUT_LIMIT[row['kind']])}")
    return "\n\n".join(parts)


FIELD = re.compile(r"^\s*\**\s*(HEADLINE_RU|TEXT_RU|HEADLINE_AZ|TEXT_AZ)\s*\**\s*:\s*\**\s*(.*)$", re.I)
CYRILLIC = re.compile(r"[А-Яа-яЁё]")


def _clean_title(value: str) -> str:
    value = re.sub(r"[*_#`]+", "", value)
    return " ".join(value.split()).strip().strip('"«»“”').strip()


def _clean_text(lines: list[str], kind: str) -> str:
    paras, cur = [], []
    for line in lines + [""]:
        line = re.sub(r"[*#`]+", "", line).strip()
        line = re.sub(r"^[-•]\s+", "— ", line)
        if line:
            cur.append(line)
        elif cur:
            paras.append(" ".join(cur))
            cur = []
    if kind == "retell":
        return " ".join(paras)
    return "\n".join(paras)


def _cyr_share(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    return sum(1 for c in letters if CYRILLIC.match(c)) / max(len(letters), 1)


def parse(reply: str, kind: str) -> tuple[str, dict]:
    """(status, поля): ok с заголовками и текстами на двух языках, dup, skip или failed."""
    head = reply.strip().strip("*. ").upper()
    if head.startswith("DUPLICATE"):
        return "dup", {}
    if head.startswith("SKIP"):
        return "skip", {}
    fields: dict[str, list[str]] = {}
    current = None
    for line in reply.splitlines():
        m = FIELD.match(line)
        if m:
            current = m.group(1).upper()
            fields[current] = [m.group(2)] if m.group(2).strip() else []
        elif current:
            fields[current].append(line)
    out = {
        "title_ru": _clean_title(" ".join(fields.get("HEADLINE_RU", []))),
        "title_az": _clean_title(" ".join(fields.get("HEADLINE_AZ", []))),
        "text_ru": _clean_text(fields.get("TEXT_RU", []), kind),
        "text_az": _clean_text(fields.get("TEXT_AZ", []), kind),
    }
    for lang in ("ru", "az"):
        title, text = out[f"title_{lang}"], out[f"text_{lang}"]
        if not (10 <= len(title) <= 200 and len(text) >= MIN_TEXT[kind]):
            return "failed", {}
    if _cyr_share(out["title_ru"] + out["text_ru"]) < 0.5 or _cyr_share(out["title_az"] + out["text_az"]) > 0.1:
        return "failed", {}
    return "ok", out


def write_one(client, row, text: str, known: list[str]) -> tuple[str, dict]:
    response = client.messages.create(
        model=config.BLOG_MODEL,
        max_tokens=MAX_TOKENS[row["kind"]],
        system=system_prompt(row["blog"], row["kind"], row["lang"]),
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": build_prompt(row, text, known)}],
    )
    if response.stop_reason != "end_turn":
        log.warning("блог: материал не получен: stop_reason=%s", response.stop_reason)
        return "failed", {}
    return parse("".join(b.text for b in response.content if b.type == "text"), row["kind"])


def used_since(conn, now: datetime, hours: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM blog_posts WHERE done_at >= ?",
                        (iso(now - timedelta(hours=hours)),)).fetchone()[0]


def budget_now(conn, now: datetime) -> int:
    return min(config.BLOG_PER_PASS, config.BLOG_DAILY_LIMIT - used_since(conn, now, 24),
               config.BLOG_HOURLY_LIMIT - used_since(conn, now, 1))


def pending(conn, now: datetime) -> list:
    """Очередь: пресс-релизы первыми, затем издания, у которых за сутки меньше всего материалов; свежие раньше."""
    rows = conn.execute(
        "SELECT * FROM blog_posts WHERE status = '' AND published_at >= ? ORDER BY published_at DESC LIMIT 500",
        (iso(now - timedelta(hours=config.BLOG_MAX_AGE_HOURS)),)).fetchall()
    done = dict(conn.execute(
        "SELECT source, COUNT(*) FROM blog_posts WHERE status = 'ok' AND done_at >= ? GROUP BY source",
        (iso(now - timedelta(hours=24)),)).fetchall())
    return sorted(rows, key=lambda r: (r["kind"] != "press", done.get(r["source"], 0), -parse_ts(r["published_at"])))


def parse_ts(value: str) -> float:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def run(conn, http, now: datetime, client=None, robots=None) -> dict:
    """Шаг сборщика: читает ленты блогов и пишет материалы в пределах лимитов."""
    stats = {"blog": 0, "blog_skipped": 0}
    if not enabled():
        return stats
    if poll_due(conn, now):
        stats["blog_found"] = poll(conn, http, now)
    robots = robots or (scrape.Robots(http, config.USER_AGENT) if http is not None else None)
    if backfill := backfill_media(conn, http, robots, BACKFILL_PER_PASS):
        stats["blog_media"] = backfill
    budget = budget_now(conn, now)
    if budget <= 0:
        return stats
    todo = pending(conn, now)[:budget]
    if not todo:
        return stats
    client = client or anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, max_retries=2, timeout=180)
    for row in todo:
        text, media, read_page = page_text(http, robots, row)
        if len(text) < 100:      # ни в ленте, ни на странице текста нет: пересказывать нечего
            status, out = "failed", {}
        else:
            try:
                status, out = write_one(client, row, text, known_titles(conn, row["blog"], now))
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
                log.warning("блог: ключ ANTHROPIC_API_KEY не принят, проверьте его в .env")
                break
            except anthropic.RateLimitError:
                log.warning("блог: лимит запросов API, продолжим в следующий обход")
                break
            except anthropic.APIConnectionError:
                log.warning("блог: нет связи с Claude API")
                break
            except anthropic.APIStatusError as exc:
                log.warning("блог: Claude API ответил HTTP %s (%s)", exc.status_code, exc.message[:200])
                break
        conn.execute(
            "UPDATE blog_posts SET status = ?, title_ru = ?, text_ru = ?, slug_ru = ?, title_az = ?, text_az = ?, "
            "slug_az = ?, image = ?, media = ?, media_done = ?, done_at = ? WHERE id = ?",
            (status, out.get("title_ru", ""), out.get("text_ru", ""), slugify(out.get("title_ru", "")),
             out.get("title_az", ""), out.get("text_az", ""), slugify(out.get("title_az", "")),
             lead_image(media), json.dumps(media, ensure_ascii=False), int(read_page or not config.BLOG_MEDIA),
             iso(now), row["id"]))
        conn.commit()
        stats["blog" if status == "ok" else "blog_skipped"] += 1
    return stats


# --- команды для сервера ---

def check(http) -> None:
    now = datetime.now(timezone.utc)
    for src in load_sources():
        try:
            resp = http.get(src["feed"])
        except httpx.HTTPError as exc:
            print(f"НЕТ  {src['blog']}/{src['kind']} {src['name']}: {type(exc).__name__}")
            continue
        if resp.status_code != 200:
            print(f"НЕТ  {src['blog']}/{src['kind']} {src['name']}: HTTP {resp.status_code}")
            continue
        items = parse_feed(resp.content, src, now)
        fresh = [i for i in items if i["published"] >= now - timedelta(hours=config.BLOG_MAX_AGE_HOURS)]
        with_text = sum(1 for i in items if len(i["text"]) >= SHORT_FEED_TEXT)
        print(f"OK   {src['blog']}/{src['kind']} {src['name']}: статей {len(items)}, свежих {len(fresh)}, "
              f"с текстом в ленте {with_text}" + (f", с фото {sum(1 for i in items if i['image'])}"
                                                  if src["kind"] == "press" else ""))


def main() -> None:
    from . import db, netclient
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args, now = sys.argv[1:], datetime.now(timezone.utc)
    with netclient.make_client() as http, db.session() as conn:
        if "--check" in args:
            check(http)
            return
        if "--hide" in args:
            post_id = int(args[args.index("--hide") + 1])
            conn.execute("UPDATE blog_posts SET hidden = 1 WHERE id = ?", (post_id,))
            print(f"Материал {post_id} скрыт с сайта.")
            return
        if "--one" in args:
            if not config.ANTHROPIC_API_KEY:
                print("Ключа ANTHROPIC_API_KEY нет в .env: блоги выключены.")
                return
            print(f"Новых статей в лентах: {poll(conn, http, now)}")
            todo = pending(conn, now)
            if not todo:
                print("Нет статей для блога.")
                return
            old = (config.BLOG_PER_PASS, config.BLOG_HOURLY_LIMIT, config.BLOG_ON, config.BLOG_POLL_MINUTES)
            config.BLOG_PER_PASS, config.BLOG_HOURLY_LIMIT, config.BLOG_ON, config.BLOG_POLL_MINUTES = 1, 10 ** 6, True, 10 ** 6
            try:
                stats = run(conn, http, now)
            finally:
                config.BLOG_PER_PASS, config.BLOG_HOURLY_LIMIT, config.BLOG_ON, config.BLOG_POLL_MINUTES = old
            row = conn.execute("SELECT * FROM blog_posts WHERE id = ?", (todo[0]["id"],)).fetchone()
            print(f"Статья: {row['source']} ({row['kind']}): {row['orig_title']}\nИтог: {row['status']}")
            if row["status"] == "ok":
                print(f"\n{row['title_ru']}\n{row['text_ru']}\n\n{row['title_az']}\n{row['text_az']}")
            print(stats)
            return
        counts = dict(conn.execute("SELECT status, COUNT(*) FROM blog_posts GROUP BY status").fetchall())
        print("Блоги:", "включены" if enabled() else
              "выключены (нет ANTHROPIC_API_KEY в .env)" if not config.ANTHROPIC_API_KEY else "выключены (GAPP_BLOG=0)")
        print(f"Модель: {config.BLOG_MODEL}, источников в blogs.yaml: {len(load_sources())}")
        print(f"Опубликовано: {counts.get('ok', 0)}, повторы: {counts.get('dup', 0)}, не по теме: {counts.get('skip', 0)}, "
              f"не вышло: {counts.get('failed', 0)}, ждут: {counts.get('', 0)}, устарели: {counts.get('old', 0)}")
        print(f"За сутки: {used_since(conn, now, 24)} из {config.BLOG_DAILY_LIMIT}, "
              f"за час: {used_since(conn, now, 1)} из {config.BLOG_HOURLY_LIMIT}")


if __name__ == "__main__":
    main()
