"""Сайт: серверный HTML без клиентского JavaScript."""
import ipaddress
import json
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import http_exception_handler as default_http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exceptions import RequestValidationError
from starlette.routing import Match
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import admin, bayram, config, db, digest, indexnow, info, kesinti, namaz, ramazan, scrape, textutil, trends, views
from .textutil import slugify

BAKU = timezone(timedelta(hours=4))
PAGE_SIZE = 60

app = FastAPI(title="Gapp.az", docs_url=None, redoc_url=None, openapi_url=None)
app.router.redirect_slashes = False  # «/адрес/» → «/адрес» постоянным 301 в http_error, а не временным 307
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(admin.router)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def parse_iso(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def short_time(value: str) -> str:
    """Время по Баку: часы и минуты для сегодняшних новостей, иначе дата."""
    dt = parse_iso(value).astimezone(BAKU)
    if dt.date() == datetime.now(BAKU).date():
        return dt.strftime("%H:%M")
    return dt.strftime("%d.%m")


def views_label(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " млн просмотров"
    if count >= 1000:
        return f"{count // 1000} тыс. просмотров"
    return f"{count} просмотров"


def duration_label(seconds: int) -> str:
    if seconds <= 0:
        return ""
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def ago_label(value: str) -> str:
    minutes = max(int((datetime.now(timezone.utc) - parse_iso(value)).total_seconds() // 60), 0)
    if minutes < 60:
        return f"{max(minutes, 1)} мин назад"
    return f"{minutes // 60} ч назад"


def full_time(value: str) -> str:
    return parse_iso(value).astimezone(BAKU).strftime("%d.%m.%Y, %H:%M")


def baku_iso(value: str) -> str:
    return parse_iso(value).astimezone(BAKU).isoformat()


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} {few}"
    return f"{n} {many}"


def sources_label(n: int, lang: str = "ru") -> str:
    if lang == "az":
        return f"{n} mənbə"
    return plural(n, "источник", "источника", "источников")


def meta_description(text: str, limit: int = 160) -> str:
    """Описание для поиска: до limit знаков, обрезано по слову."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    return (cut[:cut.rfind(" ")] if " " in cut else cut).rstrip(",;:-—") + "…"


def story_path(story) -> str:
    return f"{config.I18N[story['lang']]['story']}{story['slug']}-{story['id']}"


def pubs_label(n: int, lang: str = "ru") -> str:
    if lang == "az":
        return f"{n} xəbər"
    return plural(n, "публикация", "публикации", "публикаций")


templates.env.filters["pubs_label"] = pubs_label
templates.env.filters["short_time"] = short_time
templates.env.filters["views_label"] = views_label
templates.env.filters["duration_label"] = duration_label
templates.env.filters["ago_label"] = ago_label
templates.env.filters["full_time"] = full_time
templates.env.filters["baku_iso"] = baku_iso
templates.env.filters["sources_label"] = sources_label
def crumbs_ld(crumbs, L) -> list[dict]:
    """Хлебные крошки для Google: «Главная» и дальше путь до этой страницы."""
    items = [(L["main"], L["home"]), *crumbs]
    return [{"@type": "ListItem", "position": n, "name": name, "item": config.SITE_URL + path}
            for n, (name, path) in enumerate(items, 1)]


templates.env.globals.update(crumbs_ld=crumbs_ld, site_url=config.SITE_URL, ga_id=config.GA_ID, adsense_id=config.ADSENSE_ID, verify=config.VERIFY, telegram_public=config.TELEGRAM_PUBLIC, story_path=story_path, i18n=config.I18N)
admin.templates.env.globals["story_path"] = story_path


# Видеоплатформы, чьи плееры встраиваются на страницу. Остальные видео показываются ссылкой.
_EMBED_PREFIXES = (
    "https://www.youtube.com/embed/", "https://www.youtube-nocookie.com/embed/",
    "https://player.vimeo.com/video/", "https://rutube.ru/play/embed/", "https://rutube.ru/video/embed/",
    "https://www.dailymotion.com/embed/video/", "https://ok.ru/videoembed/",
    "https://vk.com/video_ext.php", "https://vkvideo.ru/video_ext.php",
    "https://www.facebook.com/plugins/video.php",
    "https://newstube.az/embed/", "https://www.newstube.az/embed/",  # видео Trend
)


_YOUTUBE_ID = re.compile(
    r"^(?:https?:)?//(?:(?:www\.|m\.)?youtube(?:-nocookie)?\.com/(?:embed/|shorts/|live/|v/|watch\?(?:.*&)?v=)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})", re.I)


def youtube_embed(url: str) -> str | None:
    """Любая ссылка на ролик YouTube → адрес встраиваемого плеера (или None, если это не ролик)."""
    m = _YOUTUBE_ID.match(url.strip())
    if not m:
        return None
    start = re.search(r"[?&#](?:t|start)=(\d+)s?(?:&|$)", url)
    return f"https://www.youtube.com/embed/{m.group(1)}" + (f"?start={start.group(1)}" if start else "")


_INSTAGRAM_POST = re.compile(r"^https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?(p|reel|tv)/([\w-]+)", re.I)
_TIKTOK_VIDEO = re.compile(r"^https?://(?:www\.)?tiktok\.com/@[\w.-]+/video/(\d+)", re.I)


def social_embed(url: str) -> str | None:
    """Пост или ролик Instagram, ролик TikTok → адрес их встраиваемого плеера."""
    m = _INSTAGRAM_POST.match(url.strip())
    if m:
        return f"https://www.instagram.com/{m.group(1).lower()}/{m.group(2)}/embed/"
    m = _TIKTOK_VIDEO.match(url.strip())
    if m:
        return f"https://www.tiktok.com/embed/v2/{m.group(1)}"
    return None


def media_item(item: dict) -> dict:
    """Как показать вложение: фото, встроенный плеер, файл видео или просто ссылка."""
    url = item.get("url", "")
    if item.get("type") == "image":
        return {"kind": "image", "url": url}
    youtube = youtube_embed(url)
    if youtube:
        return {"kind": "embed", "url": youtube}
    if url.startswith(_EMBED_PREFIXES):
        return {"kind": "embed", "url": url}
    social = social_embed(url)
    if social:
        return {"kind": "embed", "url": social, "tall": True}
    if urlsplit(url).path.lower().endswith((".mp4", ".webm")):
        return {"kind": "file", "url": url}
    return {"kind": "link", "url": url}


def full_blocks(body: str, media: list[dict], title: str = "", summary: str = "") -> list[dict]:
    """Абзацы статьи, между которыми расставлены её фото и видео."""
    # Уже сохранённые тексты тоже чистим: подписи, реклама, «читайте также», адрес и заголовок в начале.
    paragraphs = textutil.clean_paragraphs(body.split("\n"), title)
    # Лид, стоящий на сайте отдельно от абзацев, возвращаем в начало из анонса ленты.
    lead = textutil.missing_lead(summary, paragraphs, title)
    if lead:
        paragraphs.insert(0, lead)
    # Уже сохранённые вложения тоже чистим: значки, кнопки и реклама не показываются.
    items = [media_item(m) for m in scrape.dedupe_images(
        [m for m in media if m.get("type") == "video" or not scrape.is_junk_media(m.get("url", ""))])]
    items = items[:scrape.MEDIA_LIMIT]
    images = [m for m in items if m["kind"] == "image"]
    others = [m for m in items if m["kind"] != "image"]
    blocks = [images.pop(0)] if images else []
    extra = images + others
    step = max(2, len(paragraphs) // (len(extra) + 1)) if extra else 0
    for n, text in enumerate(paragraphs, 1):
        blocks.append({"kind": "p", "text": text})
        if extra and step and n % step == 0:
            blocks.append(extra.pop(0))
    return blocks + extra


def info_strip():
    """Курс и погода для узкой полоски над лентой; без данных или при сбое базы её просто нет."""
    try:
        with db.session() as conn:
            return info.current(conn)
    except Exception:
        return {"rates": None, "weather": None}


def render(request: Request, name: str, lang: str = "ru", **ctx) -> HTMLResponse:
    ctx.update(lang=lang, L=config.I18N[lang], strip=info_strip())
    response = templates.TemplateResponse(request, name, ctx)
    response.headers["Cache-Control"] = "public, max-age=60"
    return response


def iso_ago(**kwargs) -> str:
    return (datetime.now(timezone.utc) - timedelta(**kwargs)).strftime("%Y-%m-%dT%H:%M:%SZ")


def top_stories(conn, lang: str, rubric: str | None = None, limit: int = 8):
    """Главное сейчас: сюжеты за сутки, о которых пишут больше всего изданий. hot: 5+ изданий и обновление за последний час."""
    where, params = "lang = ? AND hidden = 0 AND last_at >= ? AND source_count >= 2", [lang, iso_ago(hours=24)]
    if rubric:
        where, params = where + " AND rubric = ?", [*params, rubric]
    return conn.execute(
        f"SELECT *, (source_count >= 5 AND last_at >= ?) AS hot FROM stories WHERE {where} "
        "ORDER BY source_count DESC, last_at DESC LIMIT ?", (iso_ago(hours=1), *params, limit)).fetchall()


def story_list(conn, lang: str, rubric: str | None, page: int):
    where, params = "WHERE lang = ? AND hidden = 0", [lang]
    if rubric:
        where, params = where + " AND rubric = ?", [lang, rubric]
    rows = conn.execute(
        f"SELECT * FROM stories {where} ORDER BY last_at DESC LIMIT ? OFFSET ?",
        (*params, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE),
    ).fetchall()
    return rows[:PAGE_SIZE], len(rows) > PAGE_SIZE


def paged(path: str, page: int) -> str:
    return path if page == 1 else f"{path}?page={page}"


def source_slug(row) -> str:
    return slugify(row["title"] or row["name"])


def active_sources(conn, lang: str) -> list[dict]:
    """Источники языковой версии для списка на сайте: имя, адрес издания и адрес страницы на gapp.az."""
    rows = conn.execute(
        "SELECT id, name, title, site FROM sources WHERE active = 1 AND lang = ?", (lang,)
    ).fetchall()
    path = config.I18N[lang]["source"]
    items = [
        {"id": r["id"], "name": r["title"] or r["name"], "site": r["site"],
         "slug": source_slug(r), "path": path + source_slug(r)}
        for r in rows
    ]
    return sorted(items, key=lambda item: item["name"].lower())


def source_page(request: Request, lang: str, slug: str, page: int):
    L = config.I18N[lang]
    with db.session() as conn:
        source = next((s for s in active_sources(conn, lang) if s["slug"] == slug), None)
        if source is None:
            raise HTTPException(404)
        rows = conn.execute(
            "SELECT a.title AS title, a.published_at AS last_at, st.id AS id, st.slug AS slug, "
            "st.lang AS lang, st.source_count AS source_count, ? AS main_source "
            "FROM articles a JOIN stories st ON st.id = a.story_id "
            "WHERE a.source_id = ? AND st.hidden = 0 ORDER BY a.published_at DESC LIMIT ? OFFSET ?",
            (source["name"], source["id"], PAGE_SIZE + 1, (page - 1) * PAGE_SIZE),
        ).fetchall()
    if page > 1 and not rows:
        raise HTTPException(404)
    return render(
        request, "list.html", lang, feed=rows[:PAGE_SIZE], page=page, has_next=len(rows) > PAGE_SIZE,
        heading=source["name"], base_path=source["path"], site_link=source["site"],
        title=L["source_title"].format(name=source["name"]),
        description=L["source_desc"].format(name=source["name"]),
        canonical=paged(source["path"], page), crumbs=[(source["name"], source["path"])],
    )


MOST_READ_MIN_VIEWS = 3        # история попадает в блок, только если её открыли хотя бы столько раз
MOST_READ_MIN_ITEMS = 3        # меньше трёх историй блок не показываем: он ещё ничего не говорит


def most_read(conn, lang: str, limit: int = 6):
    """Самые читаемые истории за последние двое суток по честному счётчику (роботы не входят)."""
    since = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    rows = conn.execute(
        "SELECT s.*, SUM(v.views) AS reads FROM views v JOIN stories s ON s.id = v.key "
        "WHERE v.kind = 'story' AND v.day >= ? AND s.lang = ? AND s.hidden = 0 "
        "GROUP BY s.id HAVING reads >= ? ORDER BY reads DESC, s.last_at DESC LIMIT ?",
        (since, lang, MOST_READ_MIN_VIEWS, limit)).fetchall()
    return rows if len(rows) >= MOST_READ_MIN_ITEMS else []


HOME_CACHE_SECONDS = 30      # главная собирается заново не чаще раза в 30 секунд: держит наплыв читателей
HOME_CACHE_PAGES = 5
_home_cache: dict[tuple, tuple[float, bytes]] = {}


def home_page(request: Request, lang: str, page: int):
    key = (str(config.DB_PATH), lang, page)
    hit = _home_cache.get(key)
    if hit and hit[0] > time.monotonic():
        with db.session() as conn:
            views.count(conn, request, section="home")       # просмотры считаются и для готовой страницы
        return HTMLResponse(hit[1], headers={"Cache-Control": "public, max-age=60"})
    response = build_home(request, lang, page)
    if HOME_CACHE_SECONDS > 0 and page <= HOME_CACHE_PAGES:
        _home_cache[key] = (time.monotonic() + HOME_CACHE_SECONDS, response.body)
    return response


def build_home(request: Request, lang: str, page: int):
    L = config.I18N[lang]
    with db.session() as conn:
        top = top_stories(conn, lang)
        feed, has_next = story_list(conn, lang, None, page)
        if page > 1 and not feed:
            raise HTTPException(404)
        sources = active_sources(conn, lang)
        popular = most_read(conn, lang) if page == 1 else []
        views.count(conn, request, section="home")
    return render(
        request, "home.html", lang, top=top, popular=popular, feed=feed, sources=sources, page=page,
        has_next=has_next, base_path=L["home"], title=L["home_title"], description=L["home_desc"],
        canonical=paged(L["home"], page),
        alternates={code: config.I18N[code]["home"] for code in config.LANGS} if page == 1 else None,
    )


def rubric_page(request: Request, lang: str, slug: str, page: int):
    L = config.I18N[lang]
    if slug not in L["rubric_names"]:
        raise HTTPException(404)
    name = L["rubric_names"][slug]
    path = L["rubric"] + slug
    with db.session() as conn:
        feed, has_next = story_list(conn, lang, slug, page)
        if page > 1 and not feed:
            raise HTTPException(404)
        top = top_stories(conn, lang, slug, 5) if page == 1 else []
        views.count(conn, request, section="rubric")
    return render(
        request, "list.html", lang, feed=feed, top=top, page=page, has_next=has_next, heading=name,
        base_path=path, active_rubric=slug,
        title=L["rubric_title"].format(name=name), description=L["rubric_desc"].format(name=name),
        canonical=paged(path, page), crumbs=[(name, path)],
        alternates={code: config.I18N[code]["rubric"] + slug for code in config.LANGS} if page == 1 else None,
    )


def story_indexable(item) -> bool:
    """Открыт ли сюжет для поиска: от INDEX_MIN_SOURCES изданий и (если INDEX_NEED_RECAP) с пересказом «Кратко»."""
    return item["source_count"] >= config.INDEX_MIN_SOURCES and (not config.INDEX_NEED_RECAP or bool(item["recap"]))


def _indexable_sql() -> str:
    """То же условие для карт сайта (параметр запроса: INDEX_MIN_SOURCES)."""
    return db.indexable_sql()


def story_headline(item) -> str:
    """Заголовок страницы сюжета: свой (написан вместе с «Кратко») или заголовок первого издания."""
    return (item["recap_title"] if "recap_title" in item.keys() else "") or item["title"]


def story_page(request: Request, slug_id: str):
    """Страница сюжета. Язык берётся из самого сюжета, чужой адрес перенаправляется."""
    slug, _, raw_id = slug_id.rpartition("-")
    if not raw_id.isdigit():
        raise HTTPException(404)
    with db.session() as conn:
        item = conn.execute("SELECT * FROM stories WHERE id = ?", (int(raw_id),)).fetchone()
        if item is None or item["hidden"]:
            raise HTTPException(404)
        if request.url.path != story_path(item):
            return RedirectResponse(story_path(item), status_code=301)
        views.count(conn, request, item["id"])
        articles = conn.execute(
            "SELECT a.*, COALESCE(NULLIF(s.title, ''), s.name) AS source_name, s.site AS source_site, s.show_text "
            "FROM articles a JOIN sources s ON s.id = a.source_id "
            "WHERE a.story_id = ? ORDER BY a.published_at",
            (item["id"],),
        ).fetchall()
        related = conn.execute(
            "SELECT * FROM stories WHERE lang = ? AND rubric = ? AND id != ? AND hidden = 0 ORDER BY last_at DESC LIMIT 8",
            (item["lang"], item["rubric"], item["id"]),
        ).fetchall()
        en_row = conn.execute("SELECT id, slug, title FROM en_news WHERE story_id = ? AND status = 'ok' AND hidden = 0",
                              (item["id"],)).fetchone()
        outage_rows = kesinti.for_articles(conn, [a["id"] for a in articles])
        outage_links = [(f"{r['day'][8:10].lstrip('0')} {config.I18N[item['lang']]['months'][int(r['day'][5:7]) - 1]}, "
                         f"{kesinti.T[item['lang']]['service'][r['service']]}: {kesinti.place_label(r, item['lang'])}",
                         kesinti.outage_path(r, item["lang"])) for r in outage_rows]
    indexable = story_indexable(item)
    # Полный текст показываем от первого источника, у которого он есть и разрешён.
    full = None
    if config.SHOW_FULL_TEXT:
        # Из источников сюжета берём статью с самым богатым набором фото (при равенстве самую раннюю).
        candidates = [(a, full_blocks(a["body"], json.loads(a["media"] or "[]"), a["title"], a["summary"]))
                      for a in articles if a["body"] and a["show_text"]]
        if candidates:
            row, blocks = max(candidates, key=lambda c: sum(b["kind"] != "p" for b in c[1]))
            # Первое фото в начале текста видно сразу: его грузим без задержки и подписываем заголовком.
            first_image = next((i for i, b in enumerate(blocks[:3]) if b["kind"] == "image"), -1)
            full = {"row": row, "blocks": blocks, "first_image": first_image}
    return render(
        request, "story.html", item["lang"], story=item, articles=articles, related=related, full=full,
        og_image=item["image"] if item["image"] and not scrape.is_junk_media(item["image"]) else None,
        outage_links=outage_links, K=kesinti.T[item["lang"]], en_row=en_row,
        indexable=indexable, active_rubric=item["rubric"],
        headline=story_headline(item),
        title=f"{story_headline(item)} | Gapp.az",
        description=meta_description(item["recap"] or item["summary"]) or story_headline(item),
        canonical=story_path(item),
        robots="index, follow, max-image-preview:large" if indexable else "noindex, follow",
    )


def search_page(request: Request, lang: str, q: str):
    L = config.I18N[lang]
    q = q.strip()
    feed = []
    if len(q) >= 3:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with db.session() as conn:
            feed = conn.execute(
                "SELECT * FROM stories WHERE lang = ? AND hidden = 0 AND title LIKE ? ESCAPE '\\' "
                "ORDER BY last_at DESC LIMIT 100",
                (lang, like),
            ).fetchall()
    return render(
        request, "list.html", lang, feed=feed, page=1, has_next=False, query=q,
        heading=f"{L['search_word']}: {q}" if q else L["search_word"], base_path=L["search"],
        title=L["search_title"], description=L["search_desc"],
        canonical=L["search"], robots="noindex, follow",
    )


def about_page(request: Request, lang: str):
    L = config.I18N[lang]
    return render(
        request, "about.html", lang, title=L["about_title"], description=L["about_desc"],
        canonical=L["about"], crumbs=[(L["about_link"], L["about"])],
        alternates={code: config.I18N[code]["about"] for code in (*config.LANGS, "en")},
    )


PAGE = Query(1, ge=1, le=500)
Q = Query("", max_length=100)


@app.get("/", response_class=HTMLResponse)
def home(request: Request, page: int = PAGE):
    return home_page(request, "ru", page)


@app.get("/az", response_class=HTMLResponse)
def home_az(request: Request, page: int = PAGE):
    return home_page(request, "az", page)


def main_news_page(request: Request, lang: str):
    L = config.I18N[lang]
    with db.session() as conn:
        feed = top_stories(conn, lang, None, 30)
    return render(
        request, "list.html", lang, feed=feed, page=1, has_next=False, heading=L["top"], intro=L["top_note"],
        base_path=L["main_news"], title=L["main_news_title"], description=L["main_news_desc"],
        canonical=L["main_news"], crumbs=[(L["top"], L["main_news"])],
        alternates={code: config.I18N[code]["main_news"] for code in config.LANGS},
    )


@app.get("/glavnoe", response_class=HTMLResponse)
def main_news(request: Request):
    return main_news_page(request, "ru")


@app.get("/az/esas", response_class=HTMLResponse)
def main_news_az(request: Request):
    return main_news_page(request, "az")


def trends_page(request: Request, lang: str):
    """Отдельная страница «О чём пишут сейчас»; на главной этого блока нет."""
    L = config.I18N[lang]
    with db.session() as conn:
        items = trends.current(conn, lang)
        views.count(conn, request, section="trends")
    return render(
        request, "trends.html", lang, trends=items, title=L["trends_title"], description=L["trends_desc"],
        canonical=L["trends_path"], crumbs=[(L["trends"], L["trends_path"])], robots="index, follow" if items else "noindex, follow",
        alternates={code: config.I18N[code]["trends_path"] for code in config.LANGS},
    )


@app.get("/trendy", response_class=HTMLResponse)
def trends_ru(request: Request):
    return trends_page(request, "ru")


@app.get("/az/trendler", response_class=HTMLResponse)
def trends_az(request: Request):
    return trends_page(request, "az")


DIGEST_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def digest_page(request: Request, lang: str, day: str | None = None):
    """Дайджест дня: свежий по короткому адресу, прошлые по дате."""
    L = config.I18N[lang]
    if day and not DIGEST_DAY.match(day):
        raise HTTPException(404)
    with db.session() as conn:
        item = digest.load(conn, lang, day)
        if item is None and day:
            raise HTTPException(404)
        archive = [r["day"] for r in conn.execute(
            "SELECT day FROM digests WHERE lang = ? ORDER BY day DESC LIMIT 15", (lang,))]
        views.count(conn, request, section="digest")
    date = digest.date_label(item["day"], lang) + " " + item["day"][:4] if item else ""
    path = L["digest"] + (f"/{day}" if day else "")
    return render(
        request, "digest.html", lang, digest=item, date=date, archive=[d for d in archive if not item or d != item["day"]],
        day_label=lambda d: digest.date_label(d, lang),
        title=L["digest_title"].format(date=date) if item else f"{L['digest_link']} | Gapp.az",
        description=L["digest_desc"], canonical=path, crumbs=[(L["digest_link"], L["digest"])] + ([(date or day, path)] if day else []),
        robots="index, follow, max-image-preview:large" if item else "noindex, follow",
        alternates=None if day else {code: config.I18N[code]["digest"] for code in config.LANGS},
    )


@app.get("/daydzhest", response_class=HTMLResponse)
def digest_ru(request: Request):
    return digest_page(request, "ru")


@app.get("/daydzhest/{day}", response_class=HTMLResponse)
def digest_ru_day(request: Request, day: str):
    return digest_page(request, "ru", day)


@app.get("/az/xulase", response_class=HTMLResponse)
def digest_az(request: Request):
    return digest_page(request, "az")


@app.get("/az/xulase/{day}", response_class=HTMLResponse)
def digest_az_day(request: Request, day: str):
    return digest_page(request, "az", day)


# --- Раздел отключений света, воды и газа (gapp/kesinti.py) ------------------------------------------

def _kesinti_alt(lang_paths) -> dict:
    return {code: lang_paths(code) for code in config.LANGS}


def kesinti_page(request: Request, lang: str, parts: list[str]):
    K = kesinti.T[lang]
    now = datetime.now(timezone.utc)
    today = kesinti.today(now)
    base = kesinti.base(lang)
    crumbs = [(K["section"], base)]
    ctx = {"K": K, "kesinti": kesinti, "today": today, "sections": [], "one": None, "robots": "index, follow"}
    with db.session() as conn:
        views.count(conn, request, section="kesinti")
        districts = [(slug, kesinti.district_name(slug, lang), kesinti.district_path(slug, lang))
                     for slug in kesinti.places.districts()]
        services = [(s, K["service"][s], kesinti.service_path(s, lang)) for s in kesinti.SERVICE_SLUGS[lang]]
        ctx.update(districts=districts, services=services)

        def day_section(day, h2, empty, link=None):
            items = kesinti.view(conn, kesinti.for_day(conn, day), lang)
            after = (K["see_tomorrow"], f"{base}/{K['tomorrow']}") if day == today else None
            return {"h2": h2, "link": link, "groups": kesinti.by_district(items), "empty": empty, "n": len(items),
                    "after": after}

        tomorrow = today + timedelta(days=1)
        rel = {K["today"]: (today, "today_word", "empty_today"), K["tomorrow"]: (tomorrow, "tomorrow_word", "empty_tomorrow")}
        if not parts:
            ctx["sections"] = [
                day_section(today, f"{K['today_word']}, {kesinti.date_label(today, lang)}", K["empty_today"],
                            f"{base}/{K['today']}"),
                day_section(tomorrow, f"{K['tomorrow_word']}, {kesinti.date_label(tomorrow, lang)}", K["empty_tomorrow"],
                            f"{base}/{K['tomorrow']}"),
            ]
            ctx.update(h1=K["section_h"], title=K["title_section"], description=K["desc_section"], canonical=base,
                       alternates=_kesinti_alt(kesinti.base))
            crumbs = crumbs[:1]
        elif len(parts) == 1 and parts[0] in rel:
            day, word_key, empty_key = rel[parts[0]]
            label = kesinti.date_label(day, lang)
            word = K[word_key]
            ctx["sections"] = [day_section(day, f"{word}, {label}", K[empty_key])]
            if parts[0] == K["today"]:
                ctx["sections"].append(day_section(tomorrow, f"{K['tomorrow_word']}, {kesinti.date_label(tomorrow, lang)}",
                                                   K["empty_tomorrow"], f"{base}/{K['tomorrow']}"))
            key = "today" if parts[0] == K["today"] else "tomorrow"
            ctx.update(h1=f"{word} ({label}): {K['section_h'][0].lower()}{K['section_h'][1:]}" if lang == "ru" else
                       f"{word} ({label}) Bakıda işıq, su və qaz olmayacaq ünvanlar",
                       title=K["title_day_rel"].format(word=word, word_l=word.lower(), date=label),
                       description=K["desc_day_rel"].format(word=word, date=label),
                       canonical=f"{base}/{parts[0]}",
                       alternates=_kesinti_alt(lambda c: f"{kesinti.base(c)}/{kesinti.T[c][key]}"))
            crumbs.append((word, f"{base}/{parts[0]}"))
        elif len(parts) == 1 and DIGEST_DAY.match(parts[0]):
            try:
                day = datetime.strptime(parts[0], "%Y-%m-%d").date()
            except ValueError:
                raise HTTPException(404)
            if abs((day - today).days) > 400:
                raise HTTPException(404)
            label = f"{kesinti.date_label(day, lang)} {day.year}"
            sec = day_section(day, label, K["empty"])
            ctx["sections"] = [sec]
            ctx.update(h1=K["title_day"].format(date=label).replace(" | Gapp.az", ""),
                       title=K["title_day"].format(date=label), description=K["desc_day_rel"].format(word=label, date="").rstrip(", "),
                       canonical=kesinti.day_path(day, lang), alternates=_kesinti_alt(lambda c: kesinti.day_path(day, c)),
                       robots="index, follow" if sec["n"] else "noindex, follow")
            crumbs.append((label, kesinti.day_path(day, lang)))
        elif len(parts) in (1, 2) and kesinti.service_from_slug(parts[0], lang):
            service = kesinti.service_from_slug(parts[0], lang)
            off = K["service_off"][service]
            if len(parts) == 1:
                upcoming = kesinti.view(conn, kesinti.for_range(conn, today, today + timedelta(days=60),
                                                                " AND service = ?", (service,)), lang)
                past = kesinti.view(conn, kesinti.for_range(conn, today - timedelta(days=kesinti.HISTORY_DAYS),
                                                            today - timedelta(days=1), " AND service = ? AND day_end < ?",
                                                            (service, today.isoformat())), lang)
                ctx["sections"] = [
                    {"h2": K["upcoming"], "list": upcoming, "empty": K["empty"], "n": len(upcoming)},
                    {"h2": K["past"].format(days=kesinti.HISTORY_DAYS), "list": list(reversed(past)), "empty": K["empty"],
                     "n": len(past)},
                ]
                ctx.update(h1=K["title_service"].format(off=off, Off=off[0].upper() + off[1:]).replace(" | Gapp.az", ""),
                           title=K["title_service"].format(off=off, Off=off[0].upper() + off[1:]),
                           description=K["desc_service"].format(off=off, Off=off[0].upper() + off[1:]),
                           canonical=kesinti.service_path(service, lang),
                           alternates=_kesinti_alt(lambda c: kesinti.service_path(service, c)))
                crumbs.append((K["service"][service], kesinti.service_path(service, lang)))
            else:
                row = conn.execute("SELECT * FROM outages WHERE service = ? AND slug = ? AND hidden = 0",
                                   (service, parts[1])).fetchone()
                if row is None:
                    raise HTTPException(404)
                item = kesinti.view(conn, [row], lang)[0]
                label = f"{item['days']} {item['day'].year}"
                ctx["one"] = item
                h = K["title_one"].format(date=label, place=item["place"], off=off, Off=off[0].upper() + off[1:])
                ctx.update(h1=h.replace(" | Gapp.az", ""), title=h,
                           description=meta_description(f"{item['place']}, {label} {item['hours']}. "
                                                        f"{', '.join(item['streets'][:8])}"),
                           canonical=item["path"], alternates=_kesinti_alt(lambda c: kesinti.outage_path(row, c)))
                crumbs += [(K["service"][service], kesinti.service_path(service, lang)), (item["short_place"], item["path"])]
        elif len(parts) in (2, 3) and parts[0] == K["city"] and parts[1] in kesinti.places.districts():
            district = parts[1]
            settlement = parts[2] if len(parts) == 3 else ""
            if settlement:
                place = kesinti.places.settlements().get(settlement)
                if place is None or place.district != district:
                    raise HTTPException(404)
                name = kesinti.settlement_name(settlement, lang)
                path = kesinti.settlement_path(district, settlement, lang)
                where, params, col, val = " AND settlement = ?", (settlement,), "settlement", settlement
            else:
                name = kesinti.district_name(district, lang)
                path = kesinti.district_path(district, lang)
                where, params, col, val = " AND district = ?", (district,), "district", district
            upcoming = kesinti.view(conn, kesinti.for_range(conn, today, today + timedelta(days=60), where, params), lang)
            past = kesinti.view(conn, kesinti.for_range(conn, today - timedelta(days=kesinti.HISTORY_DAYS),
                                                        today - timedelta(days=1), where + " AND day_end < ?",
                                                        (*params, today.isoformat())), lang)
            ctx["sections"] = [
                {"h2": K["upcoming"], "list": upcoming, "empty": K["empty"], "n": len(upcoming)},
                {"h2": K["past"].format(days=kesinti.HISTORY_DAYS), "list": list(reversed(past)), "empty": K["empty"],
                 "n": len(past)},
            ]
            if not settlement:
                ctx["settlements"] = [(p.slug, kesinti.settlement_name(p.slug, lang),
                                       kesinti.settlement_path(district, p.slug, lang))
                                      for p in kesinti.places.settlements().values() if p.district == district]
            ctx.update(h1=K["title_place"].format(place=name).replace(" | Gapp.az", ""),
                       title=K["title_place"].format(place=name),
                       description=K["desc_place"].format(place=name, days=kesinti.HISTORY_DAYS),
                       canonical=path,
                       alternates=_kesinti_alt(lambda c: kesinti.settlement_path(district, settlement, c) if settlement
                                               else kesinti.district_path(district, c)),
                       robots="index, follow" if kesinti.has_recent(conn, col, val, now) else "noindex, follow")
            crumbs.append((kesinti.district_name(district, lang), kesinti.district_path(district, lang)))
            if settlement:
                crumbs.append((name, path))
        else:
            raise HTTPException(404)
    items = [i for sec in ctx["sections"] for i in (sec.get("list") or [x for g in sec.get("groups", []) for x in g[2]])]
    ctx["osm"] = any(i["osm"] for i in items) or bool(ctx["one"] and ctx["one"]["osm"])
    return render(request, "kesinti.html", lang, crumbs=crumbs, **ctx)


@app.get("/az/kesinti", response_class=HTMLResponse)
def kesinti_az_home(request: Request):
    return kesinti_page(request, "az", [])


@app.get("/az/kesinti/{a}", response_class=HTMLResponse)
@app.get("/az/kesinti/{a}/{b}", response_class=HTMLResponse)
@app.get("/az/kesinti/{a}/{b}/{c}", response_class=HTMLResponse)
def kesinti_az(request: Request, a: str, b: str | None = None, c: str | None = None):
    return kesinti_page(request, "az", [p for p in (a, b, c) if p])


@app.get("/otklyucheniya", response_class=HTMLResponse)
def kesinti_ru_home(request: Request):
    return kesinti_page(request, "ru", [])


@app.get("/otklyucheniya/{a}", response_class=HTMLResponse)
@app.get("/otklyucheniya/{a}/{b}", response_class=HTMLResponse)
@app.get("/otklyucheniya/{a}/{b}/{c}", response_class=HTMLResponse)
def kesinti_ru(request: Request, a: str, b: str | None = None, c: str | None = None):
    return kesinti_page(request, "ru", [p for p in (a, b, c) if p])


VIDEO_LIMIT = 60
LEGACY_URL = re.compile(r"^/(?:[^/]+/|.+\.(?:html?|php|aspx?)|(?:category|tag|author|wp-[^/]+|feed|page)/.*)$")


GONE_BODY = ('<!doctype html><meta charset="utf-8"><meta name="robots" content="noindex">'
             '<title>Страница удалена | Gapp.az</title><p>Этой страницы больше нет. '
             '<a href="/">Перейти на главную</a> · <a href="/az">Ana səhifə</a></p>')


def _route_exists(path: str) -> bool:
    scope = {"type": "http", "path": path, "root_path": "", "method": "GET"}
    return any(route.matches(scope)[0] == Match.FULL for route in app.router.routes)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    """Адрес со слэшем на конце ведёт 301 на свой вариант без слэша. Неизвестный адрес старого вида
    (прежний сайт на этом домене) и устаревший ролик отдают 410: поиск быстрее забывает такие адреса."""
    path = request.url.path
    if exc.status_code == 404 and len(path) > 1 and path.endswith("/") and _route_exists(path.rstrip("/")):
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(path.rstrip("/") + query, status_code=301)
    if exc.status_code == 410 or (exc.status_code == 404 and LEGACY_URL.match(path) and "/xeber/" not in path):
        return HTMLResponse(GONE_BODY, status_code=410)
    if exc.status_code == 404:
        return not_found_page(request)
    return await default_http_exception_handler(request, exc)


def not_found_page(request: Request) -> HTMLResponse:
    """Обычная страница 404 с меню и свежими новостями вместо технического ответа."""
    path = request.url.path
    lang = "az" if path == "/az" or path.startswith("/az/") else "ru"
    try:
        with db.session() as conn:
            fresh = conn.execute(
                "SELECT * FROM stories WHERE lang = ? AND hidden = 0 AND source_count >= ? "
                "ORDER BY last_at DESC LIMIT 10", (lang, config.INDEX_MIN_SOURCES)).fetchall()
    except Exception:  # страница ошибки не должна падать из-за базы
        fresh = []
    L = config.I18N[lang]
    response = render(request, "error.html", lang, fresh=fresh, title=f"{L['notfound_h']} | Gapp.az",
                      description=L["notfound_text"], canonical=path, robots="noindex, follow")
    response.status_code = 404
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def bad_params(request: Request, exc: RequestValidationError):
    """Неверный параметр в адресе (?page=abc, ?page=9999) отвечает обычной страницей 404."""
    return not_found_page(request)


VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def video_list(conn, flag: str, limit: int = VIDEO_LIMIT, exclude: str = ""):
    """Ролики раздела: flag = popular (популярное в Азербайджане) или from_channel (азербайджанские каналы)."""
    return conn.execute(
        f"SELECT * FROM videos WHERE hidden = 0 AND {flag} = 1 AND published_at >= ? AND id != ? "
        "AND channel_id NOT IN (SELECT id FROM video_channels WHERE enabled = 0) "
        "ORDER BY views DESC LIMIT ?", (iso_ago(hours=config.VIDEO_WINDOW_HOURS), exclude, limit)).fetchall()


def video_tab(request: Request, tab: str):
    flag = "popular" if tab == "popular" else "from_channel"
    with db.session() as conn:
        rows = video_list(conn, flag)
    if tab == "popular":
        title = "Популярные видео Азербайджана за 24 часа | Gapp.az"
        description = "Самые популярные ролики YouTube в Азербайджане за последние сутки: свежие видео по числу просмотров."
        path = "/video"
    else:
        title = "Видео азербайджанских каналов за 24 часа | Gapp.az"
        description = "Новые ролики азербайджанских каналов YouTube за последние сутки, по числу просмотров."
        path = "/video/channels"
    return render(request, "video.html", "ru", videos=rows, tab=tab, hours=config.VIDEO_WINDOW_HOURS,
                  title=title, description=description, canonical=path)


@app.get("/video", response_class=HTMLResponse)
def video_page(request: Request):
    """Популярные видео YouTube в Азербайджане за сутки. Один общий раздел, без деления по языкам."""
    return video_tab(request, "popular")


@app.get("/video/channels", response_class=HTMLResponse)
def video_channels_page(request: Request):
    return video_tab(request, "channels")


@app.get("/video/{video_id}", response_class=HTMLResponse)
def video_item(request: Request, video_id: str):
    if not VIDEO_ID.match(video_id):
        raise HTTPException(404)
    with db.session() as conn:
        row = conn.execute("SELECT * FROM videos WHERE id = ? AND hidden = 0", (video_id,)).fetchone()
        if row is None:
            raise HTTPException(410)  # ролики старше недели удаляются: адрес исчез навсегда
        # Рядом показываем другие ролики из того же списка, откуда пришло это видео.
        tab = "popular" if row["popular"] or not row["from_channel"] else "channels"
        others = video_list(conn, "popular" if tab == "popular" else "from_channel", 14, video_id)
    return render(
        request, "video_item.html", "ru", video=row, others=others, tab=tab, title=f"{row['title']} | Gapp.az",
        description=f"Видео «{row['title']}», канал {row['channel']}.", canonical=f"/video/{video_id}",
        robots="noindex, follow",
    )


@app.get("/istochnik/{slug}", response_class=HTMLResponse)
def source_ru(request: Request, slug: str, page: int = PAGE):
    return source_page(request, "ru", slug, page)


@app.get("/az/menbe/{slug}", response_class=HTMLResponse)
def source_az(request: Request, slug: str, page: int = PAGE):
    return source_page(request, "az", slug, page)


@app.get("/rubrika/{slug}", response_class=HTMLResponse)
def rubric(request: Request, slug: str, page: int = PAGE):
    return rubric_page(request, "ru", slug, page)


@app.get("/az/rubrika/{slug}", response_class=HTMLResponse)
def rubric_az(request: Request, slug: str, page: int = PAGE):
    return rubric_page(request, "az", slug, page)


@app.get("/novost/{slug_id}", response_class=HTMLResponse)
@app.get("/az/xeber/{slug_id}", response_class=HTMLResponse)
def story(request: Request, slug_id: str):
    return story_page(request, slug_id)


@app.get("/poisk", response_class=HTMLResponse)
def search(request: Request, q: str = Q):
    return search_page(request, "ru", q)


@app.get("/az/axtar", response_class=HTMLResponse)
def search_az(request: Request, q: str = Q):
    return search_page(request, "az", q)


def info_page(request: Request, lang: str):
    L = config.I18N[lang]
    data = info_strip()
    weather = data["weather"]
    days = []
    for day in (weather or {}).get("forecast", []):
        date = datetime.strptime(day["date"], "%Y-%m-%d")
        days.append({**day, "label": f"{L['weekdays'][date.weekday()]} {date.day:02d}.{date.month:02d}",
                     "text": info.condition(day["symbol"], lang)})
    return render(
        request, "info.html", lang, rates=data["rates"], weather=weather, days=days,
        now_text=info.condition((weather or {}).get("symbol", ""), lang), currencies=info.CURRENCIES,
        title=L["info_title"], description=L["info_desc"], canonical=L["info"], crumbs=[(L["info_link"], L["info"])],
        alternates={code: config.I18N[code]["info"] for code in config.LANGS},
    )


# --- Короткие новости на английском (/en), пишет gapp/english.py ---
EN_PAGE_SIZE = 30
EN_SELECT = ("SELECT e.*, s.lang AS story_lang, s.slug AS story_slug, s.source_count, s.rubric, s.first_at, "
             "s.image, s.main_source FROM en_news e JOIN stories s ON s.id = e.story_id "
             "WHERE e.status = 'ok' AND e.hidden = 0 AND s.hidden = 0")
EN_SECTION_BY_RUBRIC = {rubric: (slug, name) for slug, name, rubrics in config.EN_SECTIONS for rubric in rubrics}
EN_SECTION_BY_NAME = {name: (slug, name) for slug, name, _ in config.EN_SECTIONS}


def en_path(item) -> str:
    return f"{config.I18N['en']['story']}{item['slug']}-{item['id']}"


def en_date(value: str) -> str:
    dt = parse_iso(value).astimezone(BAKU)
    return f"{dt.day} {config.I18N['en']['months'][dt.month - 1]} {dt.year}, {dt:%H:%M}"


def en_short(value: str) -> str:
    """Как short_time, но дата по-английски: «17 Dec»."""
    dt = parse_iso(value).astimezone(BAKU)
    if dt.date() == datetime.now(BAKU).date():
        return dt.strftime("%H:%M")
    return f"{dt.day} {config.I18N['en']['months'][dt.month - 1][:3]}"


def en_section_of(item) -> tuple[str, str] | None:
    """(адрес, название) раздела: от модели, у старых новостей по рубрике сюжета; иначе None."""
    if item["section"]:
        return EN_SECTION_BY_NAME.get(item["section"])
    return EN_SECTION_BY_RUBRIC.get(item["rubric"])


def en_section(item) -> str:
    found = en_section_of(item)
    return found[1] if found else ""


templates.env.filters["junk_media"] = scrape.is_junk_media
templates.env.filters["en_date"] = en_date
templates.env.filters["en_short"] = en_short
templates.env.globals.update(en_path=en_path, en_section=en_section, en_section_of=en_section_of)


def en_photo(item, links) -> tuple[str, str] | None:
    """(адрес, издание) фото для английской новости: как на странице сюжета, первое фото из статьи
    с самым богатым набором фото; если таких статей нет, картинка сюжета из ленты."""
    if config.SHOW_FULL_TEXT:
        best = None
        for a in links:
            if not (a["body"] and a["show_text"]):
                continue
            images = [b["url"] for b in full_blocks(a["body"], json.loads(a["media"] or "[]"), a["title"], a["summary"])
                      if b["kind"] == "image"]
            if images and (best is None or len(images) > best[0]):
                best = (len(images), images[0], a["source_name"])
        if best:
            return best[1], best[2]
    if item["image"] and not scrape.is_junk_media(item["image"]):
        return item["image"], item["main_source"]
    return None


def en_where(slug: str | None) -> tuple[str, list]:
    if not slug:
        return "", []
    name, rubrics = next((name, rubrics) for s, name, rubrics in config.EN_SECTIONS if s == slug)
    marks = ", ".join("?" * len(rubrics))
    return f" AND (e.section = ? OR (e.section = '' AND s.rubric IN ({marks})))", [name, *rubrics]


def en_list_page(request: Request, page: int, slug: str | None = None):
    L = config.I18N["en"]
    sections = dict(L["rubrics"])
    if slug is not None and slug not in sections:
        raise HTTPException(404)
    where, params = en_where(slug)
    with db.session() as conn:
        rows = conn.execute(f"{EN_SELECT}{where} ORDER BY e.created_at DESC LIMIT ? OFFSET ?",
                            (*params, EN_PAGE_SIZE + 1, (page - 1) * EN_PAGE_SIZE)).fetchall()
        if page > 1 and not rows:
            raise HTTPException(404)
        top = conn.execute(f"{EN_SELECT}{where} AND e.created_at >= ? ORDER BY s.source_count DESC, e.created_at DESC "
                           "LIMIT 8", (*params, iso_ago(hours=24))).fetchall() if page == 1 else []
        views.count(conn, request, section="en")
    base_path = L["home"] if slug is None else L["rubric"] + slug
    if slug is None:
        title = L["title"] if page == 1 else f"{L['h1']}, page {page} | Gapp.az"
        heading, description, crumbs = L["h1"], L["desc"], None
    else:
        name = sections[slug]
        title = L["section_title"].format(name=name) if page == 1 else f"{name}, page {page} | Gapp.az"
        heading, description, crumbs = name, L["section_desc"].format(name=name), [(name, base_path)]
    return render(
        request, "en.html", "en", items=rows[:EN_PAGE_SIZE], top=top, page=page, has_next=len(rows) > EN_PAGE_SIZE,
        base_path=base_path, heading=heading, active_rubric=slug, title=title, description=description,
        canonical=paged(base_path, page), crumbs=crumbs,
        robots="index, follow, max-image-preview:large" if rows else "noindex, follow",
    )


@app.get("/en", response_class=HTMLResponse)
def en_home(request: Request, page: int = PAGE):
    return en_list_page(request, page)


@app.get("/en/section/{slug}", response_class=HTMLResponse)
def en_section_page(request: Request, slug: str, page: int = PAGE):
    return en_list_page(request, page, slug)


@app.get("/en/news/{slug_id}", response_class=HTMLResponse)
def en_item(request: Request, slug_id: str):
    slug, _, raw_id = slug_id.rpartition("-")
    if not raw_id.isdigit():
        raise HTTPException(404)
    with db.session() as conn:
        item = conn.execute(f"{EN_SELECT} AND e.id = ?", (int(raw_id),)).fetchone()
        if item is None:
            raise HTTPException(404)
        if request.url.path != en_path(item):
            return RedirectResponse(en_path(item), status_code=301)
        story = conn.execute("SELECT * FROM stories WHERE id = ?", (item["story_id"],)).fetchone()
        links = conn.execute(
            "SELECT a.url, a.title, a.published_at, a.summary, a.body, a.media, s.show_text, "
            "COALESCE(NULLIF(s.title, ''), s.name) AS source_name "
            "FROM articles a JOIN sources s ON s.id = a.source_id WHERE a.story_id = ? ORDER BY a.published_at",
            (story["id"],)).fetchall()
        photo = en_photo(item, links)
        section = en_section_of(item)
        where, params = en_where(section[0] if section else None)
        more = conn.execute(f"{EN_SELECT}{where} AND e.id != ? ORDER BY e.created_at DESC LIMIT 8",
                            (*params, item["id"])).fetchall()
        more_label = config.I18N["en"]["section_more"].format(name=section[1]) if section else ""
        if not more:   # в разделе больше ничего: просто последние
            more = conn.execute(f"{EN_SELECT} AND e.id != ? ORDER BY e.created_at DESC LIMIT 8", (item["id"],)).fetchall()
            more_label = ""
        views.count(conn, request, section="en")
    crumbs = [(section[1], config.I18N["en"]["rubric"] + section[0])] if section else []
    return render(
        request, "en_item.html", "en", item=item, story=story, links=links, more=more, more_label=more_label, section=section,
        photo=photo, based_on=[a["url"] for a in links][:10], og_image=photo and photo[0], active_rubric=section and section[0],
        title=f"{item['title']} | Gapp.az", description=meta_description(item["text"]),
        canonical=en_path(item), crumbs=[*crumbs, (item["title"], en_path(item))]
    )


@app.get("/en/rss.xml")
def rss_en():
    with db.session() as conn:
        rows = conn.execute(f"{EN_SELECT} ORDER BY e.created_at DESC LIMIT 50").fetchall()
    items = [
        f"<item><title>{escape(r['title'])}</title><link>{config.SITE_URL}{escape(en_path(r))}</link>"
        f"<guid>{config.SITE_URL}{escape(en_path(r))}</guid>"
        f"<pubDate>{format_datetime(parse_iso(r['created_at']))}</pubDate>"
        f"<description>{escape(r['text'])}</description></item>"
        for r in rows
    ]
    return _xml(
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<title>Gapp.az: Azerbaijan news in English</title><link>{config.SITE_URL}/en</link>"
        "<description>Top stories from Azerbaijani media, summarised in English</description><language>en</language>"
        + "".join(items) + "</channel></rss>"
    )


# --- Блоги (/blog/avto, /blog/kiber и то же под /az/): пересказы и переводы пресс-релизов, пишет gapp/blog.py ---
BLOG_PAGE_SIZE = 30
BLOG_SELECT = "SELECT * FROM blog_posts WHERE status = 'ok' AND hidden = 0"


def blog_path(item, lang: str) -> str:
    return f"{config.I18N[lang]['blog']}{item['blog']}/{item['slug_' + lang]}-{item['id']}"


def blog_home(blog: str, lang: str) -> str:
    return f"{config.I18N[lang]['blog']}{blog}"


def blog_paras(text: str) -> list[str]:
    return [p for p in text.split("\n") if p.strip()]


def blog_media(item) -> tuple[str, list[dict]]:
    """(главное фото, остальные фото и видео) оригинала, по ссылке. У пересказов выключаются GAPP_BLOG_MEDIA=0."""
    if item["kind"] != "press" and not config.BLOG_MEDIA:
        return "", []
    media = [m for m in json.loads(item["media"] or "[]")
             if m.get("type") == "video" or not scrape.is_junk_media(m.get("url", ""))]
    items = [media_item(m) for m in scrape.dedupe_images(media)]
    lead = item["image"] if item["image"] and not scrape.is_junk_media(item["image"]) else ""
    if not lead:
        lead = next((m["url"] for m in items if m["kind"] == "image"), "")
    return lead, [m for m in items if not (m["kind"] == "image" and m["url"] == lead) and m["kind"] != "link"]


templates.env.globals.update(blog_path=blog_path, blog_home=blog_home, blog_paras=blog_paras, blogs=config.BLOGS)


def blog_list_page(request: Request, lang: str, blog: str, page: int):
    if blog not in config.BLOGS:
        raise HTTPException(404)
    B = config.BLOGS[blog][lang]
    with db.session() as conn:
        rows = conn.execute(f"{BLOG_SELECT} AND blog = ? ORDER BY done_at DESC LIMIT ? OFFSET ?",
                            (blog, BLOG_PAGE_SIZE + 1, (page - 1) * BLOG_PAGE_SIZE)).fetchall()
        if page > 1 and not rows:
            raise HTTPException(404)
        press = conn.execute(f"{BLOG_SELECT} AND blog = ? AND kind = 'press' ORDER BY done_at DESC LIMIT 6",
                             (blog,)).fetchall() if page == 1 else []
        views.count(conn, request, section="blog")
    base_path = blog_home(blog, lang)
    return render(
        request, "blog.html", lang, items=rows[:BLOG_PAGE_SIZE], press=press, page=page,
        has_next=len(rows) > BLOG_PAGE_SIZE, base_path=base_path, B=B, blog=blog, active_rubric=f"blog-{blog}",
        title=f"{B['h1']} | Gapp.az" if page == 1 else f"{B['name']}, {page} | Gapp.az", description=B["desc"],
        canonical=paged(base_path, page), crumbs=[(B["name"], base_path)],
        alternates={code: paged(blog_home(blog, code), page) for code in config.LANGS},
        robots="index, follow, max-image-preview:large" if rows else "noindex, follow",
    )


def blog_item_page(request: Request, lang: str, blog: str, slug_id: str):
    slug, _, raw_id = slug_id.rpartition("-")
    if blog not in config.BLOGS or not raw_id.isdigit():
        raise HTTPException(404)
    with db.session() as conn:
        item = conn.execute(f"{BLOG_SELECT} AND id = ? AND blog = ?", (int(raw_id), blog)).fetchone()
        if item is None:
            raise HTTPException(404)
        if request.url.path != blog_path(item, lang):
            return RedirectResponse(blog_path(item, lang), status_code=301)
        more = conn.execute(f"{BLOG_SELECT} AND blog = ? AND id != ? ORDER BY done_at DESC LIMIT 8",
                            (blog, item["id"])).fetchall()
        views.count(conn, request, section="blog")
    B, L = config.BLOGS[blog][lang], config.I18N[lang]
    title, text = item["title_" + lang], item["text_" + lang]
    photo, media = blog_media(item)
    return render(
        request, "blog_item.html", lang, item=item, title_text=title, paras=blog_paras(text), more=more, B=B, blog=blog,
        photo=photo, media=media, active_rubric=f"blog-{blog}", og_image=photo or None, share_title=title,
        title=f"{title} | {B['name']} Gapp.az", description=meta_description(text),
        canonical=blog_path(item, lang), crumbs=[(B["name"], blog_home(blog, lang)), (title, blog_path(item, lang))],
        alternates={code: blog_path(item, code) for code in config.LANGS},
        source_label=(L["blog_press"] if item["kind"] == "press" else L["blog_retell"]).format(name=item["source"]),
    )


@app.get("/blog", response_class=HTMLResponse)
def blog_index_ru():
    return RedirectResponse(blog_home("avto", "ru"), status_code=302)


@app.get("/az/blog", response_class=HTMLResponse)
def blog_index_az():
    return RedirectResponse(blog_home("avto", "az"), status_code=302)


@app.get("/blog/{blog}", response_class=HTMLResponse)
def blog_ru(request: Request, blog: str, page: int = PAGE):
    return blog_list_page(request, "ru", blog, page)


@app.get("/az/blog/{blog}", response_class=HTMLResponse)
def blog_az(request: Request, blog: str, page: int = PAGE):
    return blog_list_page(request, "az", blog, page)


@app.get("/blog/{blog}/{slug_id}", response_class=HTMLResponse)
def blog_item_ru(request: Request, blog: str, slug_id: str):
    return blog_item_page(request, "ru", blog, slug_id)


@app.get("/az/blog/{blog}/{slug_id}", response_class=HTMLResponse)
def blog_item_az(request: Request, blog: str, slug_id: str):
    return blog_item_page(request, "az", blog, slug_id)


@app.get("/kurs", response_class=HTMLResponse)
def info_ru(request: Request):
    return info_page(request, "ru")


@app.get("/az/kurs", response_class=HTMLResponse)
def info_az(request: Request):
    return info_page(request, "az")


# --- Время намаза по городам (gapp/namaz.py): расчёт на месте, без внешних запросов ---
def namaz_page(request: Request, lang: str, slug: str = namaz.DEFAULT):
    if slug not in namaz.BY_SLUG:
        raise HTTPException(404)
    if request.url.path.rstrip("/") != namaz.path(slug, lang):        # /namaz/baki → /namaz
        return RedirectResponse(namaz.path(slug, lang), status_code=301)
    L, N = config.I18N[lang], namaz.T[lang]
    now = datetime.now(timezone.utc)
    day = namaz.today(now)
    t = namaz.city_times(slug, day)
    label = namaz.date_label(day, L["months"])
    city_in = namaz.city_name(slug, lang, "in")
    fill = {k: namaz.hhmm(v) for k, v in t.items()}
    rows = []
    for n in range(namaz.DAYS):
        d = day + timedelta(days=n)
        td = namaz.city_times(slug, d)
        rows.append({"label": f"{L['weekdays'][d.weekday()]} {d.day:02d}.{d.month:02d}", "today": n == 0,
                     "times": [namaz.hhmm(td[k]) for k in namaz.PRAYERS]})
    next_key, next_at = namaz.next_prayer(slug, now)
    with db.session() as conn:
        views.count(conn, request, section="namaz")
    crumbs = [(N["section"], namaz.path(namaz.DEFAULT, lang))]
    if slug != namaz.DEFAULT:
        crumbs.append((namaz.city_name(slug, lang), namaz.path(slug, lang)))
    response = render(
        request, "namaz.html", lang, N=N, names=namaz.NAMES[lang], prayers=namaz.PRAYERS, today_times=fill,
        rows=rows, next_name=namaz.NAMES[lang][next_key], next_at=namaz.hhmm(next_at), slug=slug,
        ramazan_link=(ramazan.T[lang]["h1"].format(year=ramazan.YEAR, city=city_in), ramazan.path(slug, lang)),
        h1=N["h1"].format(city=city_in, date=label),
        cities=[(c[0], namaz.city_name(c[0], lang), namaz.path(c[0], lang)) for c in namaz.CITIES],
        title=N["title"].format(city=city_in, date=label),
        description=N["desc"].format(city=city_in, date=label, **fill),
        canonical=namaz.path(slug, lang), crumbs=crumbs,
        alternates={code: namaz.path(slug, code) for code in config.LANGS},
    )
    response.headers["Cache-Control"] = "public, max-age=300"
    return response


@app.get("/namaz", response_class=HTMLResponse)
@app.get("/namaz/{slug}", response_class=HTMLResponse)
def namaz_ru(request: Request, slug: str = namaz.DEFAULT):
    return namaz_page(request, "ru", slug)


@app.get("/az/namaz-vaxti", response_class=HTMLResponse)
@app.get("/az/namaz-vaxti/{slug}", response_class=HTMLResponse)
def namaz_az(request: Request, slug: str = namaz.DEFAULT):
    return namaz_page(request, "az", slug)


# --- Календарь Рамазана (gapp/ramazan.py): имсак и ифтар по дням из того же расчёта, что и намаз ---
def ramazan_page(request: Request, lang: str, slug: str = namaz.DEFAULT):
    if slug not in namaz.BY_SLUG:
        raise HTTPException(404)
    if request.url.path.rstrip("/") != ramazan.path(slug, lang):      # /ramazan/baki → /ramazan
        return RedirectResponse(ramazan.path(slug, lang), status_code=301)
    L, R, year = config.I18N[lang], ramazan.T[lang], ramazan.YEAR
    y = ramazan.YEARS[year]
    today = namaz.today()

    def label(d, weekday=False):
        text = namaz.date_label(d, L["months"])
        return f"{text} ({L['weekdays'][d.weekday()]})" if weekday else text

    rows = []
    for n, d in enumerate(ramazan.days(year), 1):
        t = ramazan.day_times(slug, d)
        rows.append({"n": n, "label": f"{L['weekdays'][d.weekday()]} {d.day:02d}.{d.month:02d}", "today": d == today,
                     "qadr": n in ramazan.QADR, "times": {k: namaz.hhmm(v) for k, v in t.items()}})
    first = rows[0]["times"]
    city = namaz.city_name(slug, lang, "in")
    start, bayram = label(y["start"]), f"{y['bayram'][0].day}–{label(y['bayram'][-1])}"
    nights = [(n, R["night"].format(date=label(ramazan.night_before(year, n)))) for n in ramazan.QADR]
    n27 = R["night"].format(date=label(ramazan.night_before(year, 27)))
    state, num = ramazan.status(today, year)
    link_name = namaz.T[lang]["section"]
    fill = {"year": year, "city": city, "start": start, "bayram": bayram, "days": y["days"],
            "city_gen": ramazan.city_gen(slug) if lang == "ru" else city}
    if state == "before":
        banner = R["before"].format(days=ramazan.days_word(num, lang), start=start)
    elif state == "during":
        t = rows[num - 1]["times"]
        banner = R["during"].format(n=num, imsak=t["imsak"], iftar=t["iftar"])
    elif state == "bayram":
        banner = R["bayram_now"]
    else:
        banner = R["after"].format(year=year, link=link_name)
    faq = [
        (R["q_start"].format(**fill), R["a_start"].format(weekday=L["weekdays"][y["start"].weekday()], **fill)),
        (R["q_bayram"].format(**fill), R["a_bayram"].format(**fill)),
        (R["q_qadr"].format(**fill), R["a_qadr"].format(nights=", ".join(s for _, s in nights), n27=n27)),
        (R["q_iftar"].format(**fill), R["a_iftar"].format(start=start, **{k: v for k, v in first.items()})),
    ]
    faq_ld = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]}
    with db.session() as conn:
        views.count(conn, request, section="ramazan")
    section = R["section"].format(year=year)
    crumbs = [(section, ramazan.path(namaz.DEFAULT, lang))]
    if slug != namaz.DEFAULT:
        crumbs.append((namaz.city_name(slug, lang), ramazan.path(slug, lang)))
    response = render(
        request, "ramazan.html", lang, R=R, rows=rows, banner=banner, slug=slug, faq=faq, faq_ld=faq_ld,
        start=start, bayram=bayram, nights=nights, n27=n27,
        h1=R["h1"].format(**fill), title=R["title"].format(**fill), description=R["desc"].format(**fill),
        namaz_link=(R["namaz"].format(city=city), namaz.path(slug, lang)),
        cities=[(c[0], namaz.city_name(c[0], lang), ramazan.path(c[0], lang)) for c in namaz.CITIES],
        canonical=ramazan.path(slug, lang), crumbs=crumbs,
        alternates={code: ramazan.path(slug, code) for code in config.LANGS},
    )
    response.headers["Cache-Control"] = "public, max-age=600"
    return response


@app.get("/ramazan", response_class=HTMLResponse)
@app.get("/ramazan/{slug}", response_class=HTMLResponse)
def ramazan_ru(request: Request, slug: str = namaz.DEFAULT):
    return ramazan_page(request, "ru", slug)


@app.get("/az/ramazan", response_class=HTMLResponse)
@app.get("/az/ramazan/{slug}", response_class=HTMLResponse)
def ramazan_az(request: Request, slug: str = namaz.DEFAULT):
    return ramazan_page(request, "az", slug)


# --- Праздники и нерабочие дни (gapp/bayram.py): таблица, переносы, длинные выходные ---
def bayram_page(request: Request, lang: str):
    L, B, year = config.I18N[lang], bayram.T[lang], bayram.YEAR
    y, names, wd = bayram.YEARS[year], bayram.NAMES[lang], bayram.WEEKDAYS[lang]
    today = namaz.today()

    def label(d):
        return namaz.date_label(d, L["months"])

    def span(a, b):
        if a == b:
            return label(a)
        return f"{a.day}–{label(b)}" if a.month == b.month else f"{label(a)} – {label(b)}"

    def run_text(d):
        a, b = bayram.off_run(d, year)
        return B["long_row"].format(span=span(a, b), n=bayram.days_word((b - a).days + 1, lang))

    rows = []
    for first, last, key in y["holidays"]:
        a, b = bayram.off_run(first, year)
        rows.append({"date": span(first, last), "weekday": ", ".join(
                         wd[(first + timedelta(days=i)).weekday()] for i in range((last - first).days + 1)),
                     "name": names[key], "mourning": key == "mourning", "on": first <= today <= last,
                     "rest": span(a, b), "rest_n": (b - a).days + 1})
    for d, key in sorted(y["transfers"].items()):
        rows.append({"date": label(d), "weekday": wd[d.weekday()], "name": B["transfer"],
                     "note": B["transfer_for"].format(name=names[key]), "on": d == today, "transfer": True,
                     "rest": "", "rest_n": 0, "sort": d})
    first_day = {names[k]: f for f, _, k in y["holidays"]}
    rows.sort(key=lambda r: r.get("sort") or first_day[r["name"]])
    long = [B["long_row"].format(span=span(a, b), n=bayram.days_word((b - a).days + 1, lang))
            for a, b in bayram.long_weekends(year)]
    hol = {k: (f, l) for f, l, k in y["holidays"]}
    by_key = {}
    for d, k in y["transfers"].items():
        by_key.setdefault(k, []).append(d)
    fill = {"year": year, "novruz": span(*hol["novruz"]), "ramazan": span(*hol["ramazan"]),
            "qurban": span(*hol["qurban"]), "work": y["work_days"], "hours": y["work_hours"]}
    tr = by_key["novruz"]
    faq = [
        (B["q_novruz"].format(**fill), B["a_novruz"].format(transfers=span(min(tr), max(tr)),
                                                            long=run_text(hol["novruz"][0]), **fill)),
        (B["q_ramazan"].format(**fill), B["a_ramazan"].format(long=run_text(hol["ramazan"][0]), **fill)),
        (B["q_qurban"].format(**fill), B["a_qurban"].format(transfer=label(by_key["qurban"][0]),
                                                            long=run_text(hol["qurban"][0]), **fill)),
        (B["q_work"].format(**fill), B["a_work"].format(**fill)),
        (B["q_rule"].format(**fill), B["a_rule"].format(
            transfers=", ".join(label(d) for d in sorted(y["transfers"])), **fill)),
    ]
    faq_ld = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]}
    now = bayram.holiday_days(year).get(today) or y["transfers"].get(today)
    nxt = bayram.next_holiday(today, year)
    if now:
        banner = B["today"].format(name=names[now])
    elif nxt:
        banner = B["next"].format(name=names[nxt[2]], date=span(nxt[0], nxt[1]),
                                  days=bayram.days_word((nxt[0] - today).days, lang))
    else:
        banner = B["over"].format(year=year)
    with db.session() as conn:
        views.count(conn, request, section="bayram")
    response = render(
        request, "bayram.html", lang, B=B, rows=rows, long=long, faq=faq, faq_ld=faq_ld, banner=banner,
        h1=B["h1"].format(**fill), title=B["title"].format(**fill), description=B["desc"].format(**fill),
        table=B["table"].format(year=year), long_h=B["long"].format(year=year), stats_h=B["stats"].format(year=year),
        stats=B["stats_text"].format(**fill), note=B["note"].format(year=year),
        ramazan_link=(B["ramazan_link"].format(year=ramazan.YEAR), ramazan.path(namaz.DEFAULT, lang)),
        namaz_link=(B["namaz_link"], namaz.path(namaz.DEFAULT, lang)),
        canonical=bayram.path(lang), crumbs=[(B["section"].format(year=year), bayram.path(lang))],
        alternates={code: bayram.path(code) for code in config.LANGS},
    )
    response.headers["Cache-Control"] = "public, max-age=600"
    return response


@app.get("/prazdniki", response_class=HTMLResponse)
def bayram_ru(request: Request):
    return bayram_page(request, "ru")


@app.get("/az/bayram-gunleri", response_class=HTMLResponse)
def bayram_az(request: Request):
    return bayram_page(request, "az")


@app.get("/o-proekte", response_class=HTMLResponse)
def about(request: Request):
    return about_page(request, "ru")


@app.get("/az/haqqinda", response_class=HTMLResponse)
def about_az(request: Request):
    return about_page(request, "az")


@app.get("/en/about", response_class=HTMLResponse)
def about_en(request: Request):
    return about_page(request, "en")


@app.get("/bot", response_class=HTMLResponse)
def bot(request: Request):
    """Страница бота: кто он, User-Agent, адреса, правила. По ней сайты и Cloudflare проверяют GappBot."""
    return render(
        request, "bot.html", title="GappBot, the Gapp.az news crawler | Gapp.az",
        description="GappBot collects news for the Gapp.az aggregator: user agent, IP addresses, robots.txt, contact.",
        canonical="/bot", user_agent=config.USER_AGENT, bot_ips=config.BOT_IPS,
        per_site=config.BODY_FETCH_PER_SITE, poll_minutes=max(1, config.POLL_INTERVAL // 60),
    )


_BOT_IPS_CREATED = datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def bot_ip_prefixes() -> list[dict]:
    """Адреса GappBot в формате списка Googlebot: {"ipv4Prefix": "1.2.3.4/32"} или {"ipv6Prefix": ...}."""
    prefixes = []
    for ip in config.BOT_IPS:
        try:
            net = ipaddress.ip_network(ip, strict=False)
        except ValueError:
            continue
        prefixes.append({f"ipv{net.version}Prefix": str(net)})
    return prefixes


@app.get("/bot/ips.txt", include_in_schema=False)
@app.get("/bot/ips.json", include_in_schema=False)
def bot_ips():
    """Список адресов GappBot в JSON (так его просит Cloudflare Verified Bots). Адрес .txt оставлен,
    потому что он уже указан в заявке; /bot/ips.json отдаёт то же самое."""
    body = json.dumps({"creationTime": _BOT_IPS_CREATED, "prefixes": bot_ip_prefixes()}, indent=2) + "\n"
    return Response(body, media_type="application/json", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/ig/{name}", include_in_schema=False)
def instagram_image(name: str):
    """Карточки для Instagram: их рисует сборщик, а Instagram забирает по публичной ссылке."""
    path = Path(config.INSTAGRAM_DIR) / name
    if not re.fullmatch(r"[\w-]+\.jpg", name) or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return RedirectResponse("/static/icon-512.png", status_code=301)


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return (
        "User-agent: *\nDisallow: /poisk\nDisallow: /az/axtar\nDisallow: /admin\nDisallow: /ig/\n\n"
        f"Sitemap: {config.SITE_URL}/sitemap.xml\nSitemap: {config.SITE_URL}/news-sitemap.xml\n"
    )


@app.get("/ads.txt", response_class=PlainTextResponse)
def ads_txt():
    pub = templates.env.globals.get("adsense_id") or ""
    if not pub:
        raise HTTPException(404)
    return f"google.com, {pub.removeprefix('ca-')}, DIRECT, f08c47fec0942fa0\n"


def _xml(body: str) -> Response:
    return Response(body, media_type="application/xml", headers={"Cache-Control": "public, max-age=300"})


@app.get("/sitemap.xml")
def sitemap():
    with db.session() as conn:
        rows = conn.execute(
            f"SELECT id, slug, lang, last_at FROM stories WHERE {_indexable_sql()} ORDER BY last_at DESC LIMIT 20000",
            (config.INDEX_MIN_SOURCES,),
        ).fetchall()
    with db.session() as conn:
        sources_by_lang = {code: active_sources(conn, code) for code in config.LANGS}
    urls = []
    for code in config.LANGS:
        L = config.I18N[code]
        urls.append(f"<url><loc>{config.SITE_URL}{L['home']}</loc></url>")
        urls.append(f"<url><loc>{config.SITE_URL}{L['main_news']}</loc></url>")
        urls.append(f"<url><loc>{config.SITE_URL}{L['info']}</loc></url>")
        urls += [f"<url><loc>{config.SITE_URL}{namaz.path(c[0], code)}</loc></url>" for c in namaz.CITIES]
        urls += [f"<url><loc>{config.SITE_URL}{ramazan.path(c[0], code)}</loc></url>" for c in namaz.CITIES]
        urls.append(f"<url><loc>{config.SITE_URL}{bayram.path(code)}</loc></url>")
        urls.append(f"<url><loc>{config.SITE_URL}{L['digest']}</loc></url>")
        urls.append(f"<url><loc>{config.SITE_URL}{L['trends_path']}</loc></url>")
        urls += [f"<url><loc>{config.SITE_URL}{L['rubric']}{slug}</loc></url>" for slug, _ in L["rubrics"]]
        urls += [f"<url><loc>{config.SITE_URL}{escape(s['path'])}</loc></url>" for s in sources_by_lang[code]]
    with db.session() as conn:
        urls += [f"<url><loc>{config.SITE_URL}{escape(path)}</loc>" + (f"<lastmod>{mod}</lastmod>" if mod else "") + "</url>"
                 for path, mod in kesinti.sitemap_paths(conn)]
    urls.append(f"<url><loc>{config.SITE_URL}/en</loc></url>")
    urls.append(f"<url><loc>{config.SITE_URL}/en/about</loc></url>")
    urls += [f"<url><loc>{config.SITE_URL}{config.I18N['en']['rubric']}{slug}</loc></url>"
             for slug, _, _ in config.EN_SECTIONS]
    with db.session() as conn:
        urls += [f"<url><loc>{config.SITE_URL}{escape(en_path(r))}</loc><lastmod>{r['created_at']}</lastmod></url>"
                 for r in conn.execute(f"{EN_SELECT} ORDER BY e.created_at DESC LIMIT 5000")]
    with db.session() as conn:
        blog_rows = conn.execute(f"{BLOG_SELECT} ORDER BY done_at DESC LIMIT 5000").fetchall()
    for code in config.LANGS:
        urls += [f"<url><loc>{config.SITE_URL}{blog_home(b, code)}</loc></url>" for b in config.BLOGS]
        urls += [f"<url><loc>{config.SITE_URL}{escape(blog_path(r, code))}</loc><lastmod>{r['done_at']}</lastmod></url>"
                 for r in blog_rows]
    urls.append(f"<url><loc>{config.SITE_URL}/video</loc></url>")
    urls.append(f"<url><loc>{config.SITE_URL}/video/channels</loc></url>")
    urls += [
        f"<url><loc>{config.SITE_URL}{escape(story_path(r))}</loc><lastmod>{r['last_at']}</lastmod></url>"
        for r in rows
    ]
    return _xml(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(urls) + "</urlset>"
    )


@app.get("/news-sitemap.xml")
def news_sitemap():
    with db.session() as conn:
        rows = conn.execute(
            f"SELECT * FROM stories WHERE {_indexable_sql()} AND first_at >= ? "
            "ORDER BY first_at DESC LIMIT 1000",
            (config.INDEX_MIN_SOURCES, iso_ago(hours=48)),
        ).fetchall()
    urls = [
        f"<url><loc>{config.SITE_URL}{escape(story_path(r))}</loc><news:news><news:publication>"
        f"<news:name>Gapp.az</news:name><news:language>{r['lang']}</news:language></news:publication>"
        f"<news:publication_date>{r['first_at']}</news:publication_date>"
        f"<news:title>{escape(story_headline(r))}</news:title></news:news></url>"
        for r in rows
    ]
    with db.session() as conn:
        en_rows = conn.execute(f"{EN_SELECT} AND e.created_at >= ? ORDER BY e.created_at DESC LIMIT 200",
                               (iso_ago(hours=48),)).fetchall()
    urls += [
        f"<url><loc>{config.SITE_URL}{escape(en_path(r))}</loc><news:news><news:publication>"
        f"<news:name>Gapp.az</news:name><news:language>en</news:language></news:publication>"
        f"<news:publication_date>{r['created_at']}</news:publication_date>"
        f"<news:title>{escape(r['title'])}</news:title></news:news></url>"
        for r in en_rows
    ]
    return _xml(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">' + "".join(urls) + "</urlset>"
    )


def rss_feed(lang: str) -> Response:
    L = config.I18N[lang]
    with db.session() as conn:
        rows = conn.execute(
            "SELECT * FROM stories WHERE lang = ? AND hidden = 0 ORDER BY last_at DESC LIMIT 50", (lang,)
        ).fetchall()
    items = [
        f"<item><title>{escape(r['title'])}</title><link>{config.SITE_URL}{escape(story_path(r))}</link>"
        f"<guid>{config.SITE_URL}{escape(story_path(r))}</guid>"
        f"<pubDate>{format_datetime(parse_iso(r['first_at']))}</pubDate>"
        f"<description>{escape(r['summary'])}</description></item>"
        for r in rows
    ]
    return _xml(
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<title>Gapp.az</title><link>{config.SITE_URL}{L['home']}</link>"
        f"<description>{L['rss_desc']}</description><language>{lang}</language>"
        + "".join(items) + "</channel></rss>"
    )


@app.get("/rss.xml")
def rss():
    return rss_feed("ru")


@app.get("/az/rss.xml")
def rss_az():
    return rss_feed("az")


@app.get("/healthz", response_class=PlainTextResponse)
def healthz():
    with db.session() as conn:
        conn.execute("SELECT 1").fetchone()
    return "ok"


@app.get("/{name}.txt", response_class=PlainTextResponse, include_in_schema=False)
def indexnow_key(name: str):
    """Файл ключа IndexNow: Bing и Яндекс проверяют по нему, что адреса прислал владелец сайта."""
    with db.session() as conn:
        key = indexnow.get_key(conn, create=False)
    if not key or name != key:
        raise HTTPException(404)
    return key
