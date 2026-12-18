"""Автопубликация в Instagram через официальный Instagram Graph API (вход через Facebook).

Несколько раз в день (по умолчанию в 9, 14 и 20 часов по Баку) выходит обложка со списком и по карточке
на каждую из 5 главных историй: в режиме both (по умолчанию) и каруселью в ленте, и отдельными историями;
в режиме stories только истории, в режиме feed только карусель. Ссылку-стикер в историю API поставить не даёт. Карточки рисует сам сервер (Pillow) в цветах сайта.
Ссылки в постах Instagram не кликаются, поэтому подпись заканчивается «ссылка в профиле».

Нужно в .env на сервере: GAPP_INSTAGRAM_ID (id профессионального аккаунта Instagram, привязанного
к странице Facebook). Токен берётся из GAPP_FACEBOOK_TOKEN (или отдельный GAPP_INSTAGRAM_TOKEN);
у него должны быть права instagram_basic и instagram_content_publish. Без id ничего не происходит.

    docker compose exec collector python -m gapp.instagram            проверка (и подсказка id)
    docker compose exec collector python -m gapp.instagram --preview  нарисовать карточки, не публикуя
    docker compose exec collector python -m gapp.instagram --now      опубликовать выпуск сейчас
"""
import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont

from . import config, db
from .facebook import API, _error  # noqa: F401  (импорт facebook заодно прячет токены в журнале httpx)
from .telegram import iso

log = logging.getLogger("gapp.instagram")
TZ = timezone(timedelta(hours=4))   # Баку
SLOT_HOURS = 2                      # выпуск возможен в течение двух часов после назначенного часа
KEEP_DAYS = 3                       # старые картинки удаляются
FEED = (1080, 1350)                 # 4:5, самый крупный формат ленты Instagram
STORY = (1080, 1920)                # 9:16, истории; сверху и снизу ~250 px закрывает интерфейс
BLUE, BLUE_DARK, RED = "#1a6fe0", "#1a5fd0", "#d93025"
INK, GRAY, BG = "#1f1f1f", "#5c5c5c", "#f6f6f6"
PAD = 72
_sleep = time.sleep                 # в тестах подменяется

TEXT = {
    "ru": {"cover": "Главные новости", "more": "Подробнее на Gapp.az — ссылка в профиле",
           "head": "Главное на Gapp.az", "tags": "#новости #Азербайджан #Баку #gappaz"},
    "az": {"cover": "Əsas xəbərlər", "more": "Ətraflı Gapp.az-da — link profildə",
           "head": "Gapp.az-da əsas xəbərlər", "tags": "#xəbərlər #Azərbaycan #Bakı #gappaz"},
}

FONT_DIRS = ("/usr/share/fonts/truetype/liberation", "/usr/share/fonts/truetype/liberation2",
             "/usr/share/fonts/truetype/dejavu")


def _font_path(bold: bool) -> str | None:
    names = (("LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf") if bold
             else ("LiberationSans-Regular.ttf", "DejaVuSans.ttf"))
    for name in names:
        for folder in FONT_DIRS:
            if (Path(folder) / name).exists():
                return str(Path(folder) / name)
    return None


def font(size: int, bold: bool = True):
    path = _font_path(bold)
    return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)


def enabled() -> bool:
    return bool(config.INSTAGRAM_ID and config.INSTAGRAM_TOKEN)


def base() -> str:
    return f"{API}/{config.INSTAGRAM_API_VERSION}"


# ---------- карточки ----------

def wrap(draw, text: str, fnt, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        probe = f"{line} {word}".strip()
        if draw.textlength(probe, font=fnt) <= width or not line:
            line = probe
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def fit(draw, text: str, width: int, height: int, sizes, spacing: float = 1.22, max_lines: int = 99):
    """Самый крупный шрифт, при котором текст влезает в рамку. Если не влез и самый мелкий, обрезаем с «…»."""
    for size in sizes:
        fnt = font(size)
        lines = wrap(draw, text, fnt, width)
        if len(lines) <= max_lines and len(lines) * size * spacing <= height:
            return fnt, lines, int(size * spacing)
    size = sizes[-1]
    fnt = font(size)
    lines = wrap(draw, text, fnt, width)
    keep = max(1, min(max_lines, int(height // (size * spacing))))
    if len(lines) > keep:
        lines = lines[:keep]
        while lines[-1] and draw.textlength(lines[-1] + "…", font=fnt) > width:
            lines[-1] = lines[-1].rsplit(" ", 1)[0] if " " in lines[-1] else lines[-1][:-1]
        lines[-1] += "…"
    return fnt, lines, int(size * spacing)


def date_label(now: datetime, lang: str) -> str:
    local = now.astimezone(TZ)
    month = config.I18N[lang]["months"][local.month - 1]
    return f"{local.day} {month}, {local:%H:%M}"


def pubs(n: int, lang: str) -> str:
    if lang == "az":
        return f"{n} nəşr yazır"
    if n % 10 == 1 and n % 100 != 11:
        word = "издание пишет"
    elif n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        word = "издания пишут"
    else:
        word = "изданий пишут"
    return f"{n} {word} об этом"


def _footer(draw, size, lang: str, color: str, line: str) -> None:
    W, H = size
    bottom = H - (300 if H > W * 1.5 else 0)     # в истории подпись выше, чтобы её не закрыло поле ответа
    draw.rectangle([0, bottom - 120, W, bottom - 114], fill=line)
    draw.text((PAD, bottom - 60), TEXT[lang]["more"], font=font(38), fill=color, anchor="lm")


def cover_card(stories, now: datetime, size=FEED) -> Image.Image:
    W, H = size
    lang = stories[0]["lang"]
    off = 230 if H > W * 1.5 else 0           # отступ сверху для историй
    img = Image.new("RGB", size, BLUE)
    d = ImageDraw.Draw(img)
    d.text((PAD, 150 + off), "Gapp.az", font=font(120), fill="white", anchor="ls")
    d.text((PAD, 250 + off), TEXT[lang]["cover"], font=font(64), fill="white", anchor="ls")
    d.text((PAD, 315 + off), date_label(now, lang), font=font(42, bold=False), fill="#dbe8ff", anchor="ls")
    top, bottom = 370 + off, H - 150 - (300 if off else 0)
    step = (bottom - top) // len(stories)
    for n, st in enumerate(stories, 1):
        y = top + (n - 1) * step
        d.rectangle([PAD, y, W - PAD, y + 2], fill="#5d98ec")
        d.text((PAD, y + 28), str(n), font=font(60), fill="white", anchor="lt")
        fnt, lines, lh = fit(d, st["title"], W - 2 * PAD - 80, step - 40,
                             range(50, 33, -2) if off else range(42, 31, -2), max_lines=3)
        for i, text in enumerate(lines):
            d.text((PAD + 80, y + 30 + i * lh), text, font=fnt, fill="white")
    _footer(d, size, lang, "white", "#5d98ec")
    return img


def story_card(story, n: int, total: int, size=FEED) -> Image.Image:
    W, H = size
    lang = story["lang"]
    off = 230 if H > W * 1.5 else 0
    img = Image.new("RGB", size, BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 150 + off], fill=BLUE)
    d.text((PAD, 75 + off), "Gapp.az", font=font(68), fill="white", anchor="lm")
    d.text((W - PAD, 75 + off), f"{n} / {total}", font=font(46, bold=False), fill="white", anchor="rm")
    rubric = config.I18N[lang]["rubric_names"].get(story["rubric"] or "", "")
    top, bottom = 230 + off, H - 170 - (300 if off else 0)
    tag_h = 110 if rubric else 0
    sizes = range(96, 49, -4) if off else range(86, 45, -4)
    fnt, lines, lh = fit(d, story["title"], W - 2 * PAD, bottom - top - tag_h - 130, sizes)
    block = tag_h + len(lines) * lh + 30 + 90
    y = top + max(0, (bottom - top - block) // 2)   # блок посередине свободного места
    if rubric:
        f = font(36)
        tw = d.textlength(rubric.upper(), font=f)
        d.rectangle([PAD, y, PAD + tw + 36, y + 62], fill=RED)
        d.text((PAD + 18, y + 31), rubric.upper(), font=f, fill="white", anchor="lm")
        y += tag_h
    for i, text in enumerate(lines):
        d.text((PAD, y + i * lh), text, font=fnt, fill=INK)
    y += len(lines) * lh + 30
    meta = pubs(story["source_count"], lang) + (f" · {story['main_source']}" if story["main_source"] else "")
    d.rectangle([PAD, y, PAD + 90, y + 8], fill=BLUE)
    d.text((PAD, y + 40), meta, font=font(40, bold=False), fill=GRAY, anchor="lt")
    _footer(d, size, lang, BLUE_DARK, BLUE)
    return img


def render(stories, now: datetime, size=FEED) -> list[str]:
    """Рисует обложку и карточки, сохраняет JPEG в INSTAGRAM_DIR, возвращает имена файлов."""
    folder = Path(config.INSTAGRAM_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - KEEP_DAYS * 86400
    for old in folder.glob("*.jpg"):
        if old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)
    kind = "s" if size == STORY else "f"
    stamp = f"{now.astimezone(TZ):%Y%m%d-%H%M%S}-{stories[0]['lang']}-{kind}"
    images = [cover_card(stories, now, size)] + [story_card(st, i, len(stories), size)
                                                  for i, st in enumerate(stories, 1)]
    names = []
    for i, image in enumerate(images):
        name = f"{stamp}-{i}.jpg"
        image.save(folder / name, "JPEG", quality=90, optimize=True)
        names.append(name)
    return names


def image_url(name: str) -> str:
    return f"{config.SITE_URL}/ig/{name}"


def caption(stories, now: datetime) -> str:
    t = TEXT[stories[0]["lang"]]
    day = date_label(now, stories[0]["lang"]).split(",")[0]
    items = "\n".join(f"{n}. {st['title']}" for n, st in enumerate(stories, 1))
    return f"{t['head']} · {day}\n\n{items}\n\n{t['more']}\n\n{t['tags']}"[:2200]


# ---------- расписание и публикация ----------

def slot_start(now: datetime) -> datetime | None:
    """Начало текущего окна выпуска (по Баку) или None, если сейчас не время."""
    local = now.astimezone(TZ)
    for hour in reversed(config.INSTAGRAM_HOURS):
        start = local.replace(hour=hour % 24, minute=0, second=0, microsecond=0)
        if start <= local < start + timedelta(hours=SLOT_HOURS):
            return start
    return None


def pick_stories(conn, now: datetime):
    return conn.execute(
        "SELECT * FROM stories WHERE lang = ? AND hidden = 0 AND source_count >= ? AND last_at >= ? "
        "AND id NOT IN (SELECT story_id FROM instagram_posted) ORDER BY source_count DESC, last_at DESC LIMIT ?",
        (config.INSTAGRAM_LANG, config.INSTAGRAM_MIN_SOURCES,
         iso(now - timedelta(hours=config.INSTAGRAM_WINDOW_HOURS)), config.INSTAGRAM_SIZE),
    ).fetchall()


def _post(client: httpx.Client, path: str, fields: dict) -> str | None:
    try:
        # Токен идёт в теле запроса, а не в адресе, чтобы не попасть в журналы.
        resp = client.post(f"{base()}/{path}", data={**fields, "access_token": config.INSTAGRAM_TOKEN})
    except httpx.HTTPError as exc:
        log.warning("Instagram: %s", type(exc).__name__)
        return None
    if resp.status_code != 200:
        log.warning("Instagram: %s", _error(resp))
        return None
    return str(resp.json().get("id", "")) or None


def _wait_ready(client: httpx.Client, container: str, tries: int = 12, pause: float = 5) -> bool:
    for _ in range(tries):
        try:
            resp = client.get(f"{base()}/{container}",
                              params={"fields": "status_code", "access_token": config.INSTAGRAM_TOKEN})
            status = resp.json().get("status_code") if resp.status_code == 200 else "ERROR"
        except (httpx.HTTPError, ValueError):
            status = None
        if status == "FINISHED":
            return True
        if status in ("ERROR", "EXPIRED"):
            log.warning("Instagram: карусель не обработана (%s)", status)
            return False
        _sleep(pause)
    log.warning("Instagram: карусель не успела обработаться")
    return False


def _record(conn, now: datetime, stories, post_id: str) -> None:
    conn.executemany("INSERT OR IGNORE INTO instagram_posted(story_id, posted_at, post_id) VALUES(?, ?, ?)",
                     [(st["id"], iso(now), post_id) for st in stories])
    conn.commit()


def publish_stories(conn, client: httpx.Client, now: datetime, stories) -> bool:
    """Режим stories: обложка и карточки выходят отдельными историями, по порядку.
    Ссылку-стикер API Instagram поставить не даёт, поэтому на карточке «ссылка в профиле»."""
    names = render(stories, now, STORY)
    done = 0
    for i, name in enumerate(names):
        container = _post(client, f"{config.INSTAGRAM_ID}/media", {"media_type": "STORIES", "image_url": image_url(name)})
        if container is None or not _wait_ready(client, container):
            break
        post_id = _post(client, f"{config.INSTAGRAM_ID}/media_publish", {"creation_id": container})
        if post_id is None:
            break
        done += 1
        if i:                                   # 0 это обложка, дальше по истории на карточку
            _record(conn, now, [stories[i - 1]], post_id)
    if done:
        log.info("Instagram: опубликовано историй %d из %d", done, len(names))
    return done > 1


def modes() -> set[str]:
    """GAPP_INSTAGRAM_MODE: stories, feed или both (и истории, и пост-карусель в ленте)."""
    value = config.INSTAGRAM_MODE.replace(" ", "").lower()
    if value in ("both", "all"):
        return {"stories", "feed"}
    return {m for m in value.split(",") if m in ("stories", "feed")} or {"stories"}


def publish(conn, client: httpx.Client, now: datetime, stories) -> bool:
    """Сначала пост в ленту (он важнее: остаётся в профиле), потом истории. Успех, если вышло хоть что-то."""
    ok = False
    if "feed" in modes():
        ok = publish_feed(conn, client, now, stories)
    if "stories" in modes():
        ok = publish_stories(conn, client, now, stories) or ok
    return ok


def publish_feed(conn, client: httpx.Client, now: datetime, stories) -> bool:
    names = render(stories, now)
    children = []
    for name in names:
        child = _post(client, f"{config.INSTAGRAM_ID}/media", {"image_url": image_url(name), "is_carousel_item": "true"})
        if child is None:
            return False
        children.append(child)
    container = _post(client, f"{config.INSTAGRAM_ID}/media",
                      {"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption(stories, now)})
    if container is None or not _wait_ready(client, container):
        return False
    post_id = _post(client, f"{config.INSTAGRAM_ID}/media_publish", {"creation_id": container})
    if post_id is None:
        return False
    _record(conn, now, stories, post_id)
    log.info("Instagram: опубликована карусель %s", post_id)
    return True


def run(conn, client: httpx.Client, now: datetime, force: bool = False) -> dict:
    """Шаг сборщика: в назначенные часы один выпуск из INSTAGRAM_SIZE главных историй."""
    stats = {"instagram": 0}
    if not enabled():
        return stats
    if not force:
        start = slot_start(now)
        if start is None or conn.execute("SELECT 1 FROM instagram_posted WHERE posted_at >= ? LIMIT 1",
                                         (iso(start),)).fetchone():
            return stats
    stories = pick_stories(conn, now)
    if len(stories) < min(3, config.INSTAGRAM_SIZE):
        return stats
    if publish(conn, client, now, stories):
        stats["instagram"] = 1
    return stats


def check(client: httpx.Client) -> str:
    """Проверяет токен и аккаунт. Если id ещё не вписан, ищет Instagram, привязанный к странице Facebook."""
    token = config.INSTAGRAM_TOKEN
    if not token:
        return "Instagram выключен: в .env нет GAPP_FACEBOOK_TOKEN (или GAPP_INSTAGRAM_TOKEN)."
    try:
        if not config.INSTAGRAM_ID:
            if not config.FACEBOOK_PAGE_ID:
                return "Instagram выключен: нет GAPP_INSTAGRAM_ID и GAPP_FACEBOOK_PAGE_ID."
            resp = client.get(f"{base()}/{config.FACEBOOK_PAGE_ID}",
                              params={"fields": "name,instagram_business_account{id,username}", "access_token": token})
            if resp.status_code != 200:
                return f"Ошибка: {_error(resp)}"
            page = resp.json()
            acc = page.get("instagram_business_account")
            if not acc:
                return (f"К странице {page.get('name')} не привязан профессиональный Instagram "
                        "(или у токена нет прав instagram_basic).")
            return (f"Найден Instagram @{acc.get('username')}. Впишите в .env строку GAPP_INSTAGRAM_ID={acc.get('id')} "
                    "и перезапустите: docker compose up -d")
        resp = client.get(f"{base()}/{config.INSTAGRAM_ID}", params={"fields": "id,username", "access_token": token})
    except httpx.HTTPError as exc:
        return f"Instagram недоступен: {type(exc).__name__}"
    if resp.status_code != 200:
        return f"Ошибка: {_error(resp)}"
    acc = resp.json()
    hours = ", ".join(f"{h}:00" for h in config.INSTAGRAM_HOURS)
    return f"Токен рабочий. Instagram: @{acc.get('username')} (id {acc.get('id')}). Выпуски по Баку: {hours}."


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    args = sys.argv[1:]
    now = datetime.now(timezone.utc)
    if "--preview" in args:
        stories = pick_stories(db.connect(), now)
        if not stories:
            print("Нет подходящих историй для карточек.")
        sizes = [FEED] * ("feed" in modes()) + [STORY] * ("stories" in modes())
        for name in [n for size in sizes for n in render(stories, now, size)] if stories else []:
            print(image_url(name))
        sys.exit(0)
    with httpx.Client(timeout=30) as c:
        print(check(c))
        if "--now" in args and enabled():
            ok = run(db.connect(), c, now, force=True)["instagram"]
            print("Опубликовано." if ok else "Не опубликовано: мало новых историй или ошибка выше.")
