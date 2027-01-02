"""Сбор новостей с сайтов без RSS: карты сайта и страницы разделов.

Три источника кандидатов:
  * карта сайта для Google News: в ней уже есть заголовок, дата и язык;
  * обычная карта сайта: только адреса и даты, остальное берём со страницы;
  * страница раздела: ссылки, подходящие под шаблон адреса статьи.
Данные статьи читаются из разметки, которую сайты делают для соцсетей
и поисковиков: Open Graph, JSON-LD, обычные meta-теги.
"""
import json
import re
import urllib.robotparser
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from .textutil import clean_paragraphs, clean_text, make_summary

_NS_NEWS = "{http://www.google.com/schemas/sitemap-news/0.9}"
_NS_IMAGE = "{http://www.google.com/schemas/sitemap-image/1.1}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_date(value: str | None) -> datetime | None:
    """Разбирает дату ISO 8601. Без часового пояса считает её UTC."""
    if not value:
        return None
    value = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        try:
            dt = datetime.fromisoformat(value[:10])
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_sitemap(body: bytes) -> tuple[str, list[dict]]:
    """Возвращает ("index", вложенные карты) или ("urlset", кандидаты)."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return "invalid", []
    kind = "index" if _local(root.tag) == "sitemapindex" else "urlset"
    items = []
    for node in root:
        entry = {"url": "", "date": None, "title": "", "lang": "", "image": ""}
        for child in node:
            name = _local(child.tag)
            if name == "loc":
                entry["url"] = (child.text or "").strip()
            elif name == "lastmod":
                entry["date"] = entry["date"] or parse_date(child.text)
            elif child.tag == _NS_NEWS + "news":
                for sub in child.iter():
                    sub_name = _local(sub.tag)
                    if sub_name == "title":
                        entry["title"] = clean_text(sub.text)
                    elif sub_name == "publication_date":
                        entry["date"] = parse_date(sub.text) or entry["date"]
                    elif sub_name == "language":
                        entry["lang"] = (sub.text or "").strip().lower()
            elif child.tag == _NS_IMAGE + "image":
                for sub in child.iter():
                    if _local(sub.tag) == "loc" and not entry["image"]:
                        entry["image"] = (sub.text or "").strip()
        if entry["url"].startswith(("http://", "https://")):
            items.append(entry)
    return kind, items


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.feeds: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "link" and a.get("href") and "alternate" in (a.get("rel") or "").lower():
            if (a.get("type") or "").lower() in ("application/rss+xml", "application/atom+xml"):
                self.feeds.append(a["href"])


def page_links(html: str, base_url: str) -> tuple[list[str], list[str]]:
    """Все ссылки страницы на тот же сайт и объявленные на ней ленты."""
    parser = _LinkParser()
    try:
        parser.feed(html)
    except Exception:  # кривая вёрстка не должна ронять сборщик
        pass
    host = urlsplit(base_url).netloc.lower().removeprefix("www.")
    links, seen = [], set()
    for href in parser.links:
        url = urljoin(base_url, href).split("#", 1)[0]
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            continue
        if parts.netloc.lower().removeprefix("www.") != host or url in seen:
            continue
        seen.add(url)
        links.append(url)
    return links, [urljoin(base_url, f) for f in parser.feeds]


def links_matching(html: str, base_url: str, pattern: str) -> list[dict]:
    regex = re.compile(pattern)
    links, _ = page_links(html, base_url)
    return [
        {"url": u, "date": None, "title": "", "lang": "", "image": ""}
        for u in links if regex.search(urlsplit(u).path)
    ]


def guess_pattern(links: list[str], minimum: int = 8) -> str:
    """Подбирает шаблон адреса статьи: самая частая форма пути с числом внутри."""
    shapes: dict[tuple, int] = {}
    for url in links:
        segments = [s for s in urlsplit(url).path.split("/") if s]
        if not segments or not any(re.search(r"\d{3,}", s) for s in segments):
            continue
        shape = []
        for seg in segments:
            if re.fullmatch(r"\d+", seg):
                shape.append(r"\d+")
            elif re.search(r"\d{3,}", seg) or len(seg) > 25:
                shape.append(r"[^/]+")
            else:
                shape.append(re.escape(seg))
        shapes[tuple(shape)] = shapes.get(tuple(shape), 0) + 1
    if not shapes:
        return ""
    best, count = max(shapes.items(), key=lambda kv: kv[1])
    # Статьи разных разделов отличаются одним сегментом пути: пробуем его обобщить.
    merged: dict[tuple, int] = {}
    for shape, n in shapes.items():
        for pos, seg in enumerate(shape):
            if seg not in (r"\d+", r"[^/]+"):
                key = shape[:pos] + (r"[^/]+",) + shape[pos + 1:]
                merged[key] = merged.get(key, 0) + n
    if merged:
        g_best, g_count = max(merged.items(), key=lambda kv: kv[1])
        if g_count >= count * 2:
            best, count = g_best, g_count
    return "^/" + "/".join(best) + "/?$" if count >= minimum else ""


class _MetaParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.lang = ""
        self.title = ""
        self.jsonld: list[str] = []
        self._in_title = False
        self._in_jsonld = False
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = (a.get("lang") or "").lower()
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if key and a.get("content") and key not in self.meta:
                self.meta[key] = a["content"]
        elif tag == "title" and not self.title:
            self._in_title, self._buf = True, []
        elif tag == "script" and (a.get("type") or "").lower() == "application/ld+json":
            self._in_jsonld, self._buf = True, []

    def handle_data(self, data):
        if self._in_title or self._in_jsonld:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag == "title" and self._in_title:
            self.title, self._in_title = "".join(self._buf), False
        elif tag == "script" and self._in_jsonld:
            self.jsonld.append("".join(self._buf))
            self._in_jsonld = False


def _jsonld_articles(blocks: list[str]):
    for raw in blocks:
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                stack.extend(node.get("@graph") or [])
                kind = node.get("@type")
                kinds = kind if isinstance(kind, list) else [kind]
                if any(isinstance(k, str) and k.endswith("Article") for k in kinds):
                    yield node


def article_meta(html: str) -> dict:
    """Заголовок, анонс, картинка, дата и язык из разметки страницы статьи."""
    parser = _MetaParser()
    try:
        parser.feed(html)
    except Exception:
        pass
    meta = parser.meta
    result = {
        "title": clean_text(meta.get("og:title") or meta.get("twitter:title") or ""),
        "summary": make_summary(meta.get("og:description") or meta.get("description") or ""),
        "image": meta.get("og:image") or meta.get("twitter:image") or "",
        "date": parse_date(
            meta.get("article:published_time") or meta.get("datepublished")
            or meta.get("og:article:published_time") or meta.get("pubdate")
        ),
        "lang": parser.lang or (meta.get("og:locale") or "").lower(),
        "type": (meta.get("og:type") or "").lower(),
    }
    for node in _jsonld_articles(parser.jsonld):
        if not result["title"] and isinstance(node.get("headline"), str):
            result["title"] = clean_text(node["headline"])
        if not result["date"] and isinstance(node.get("datePublished"), str):
            result["date"] = parse_date(node["datePublished"])
        if not result["summary"] and isinstance(node.get("description"), str):
            result["summary"] = make_summary(node["description"])
        result["type"] = result["type"] or "article"
    if not result["title"]:
        result["title"] = clean_text(parser.title)
    if not result["image"].startswith(("http://", "https://")):
        result["image"] = ""
    return result


_SKIP_TAGS = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form",
              "figure", "figcaption", "button", "select", "iframe", "svg", "template"}
_CHROME_TAGS = {"nav", "footer", "header", "aside", "form", "noscript", "template"}
_BLOCK_TAGS = {"div", "article", "section", "main", "td", "body"}
# Блоки «читайте также», ленты, виджеты: по классу или id. Их картинки не относятся к статье.
_CHROME_CLASS = re.compile(
    r"related|similar|recommend|read-?more|also|more-news|latest|popular|trending|most-?read|"
    r"sidebar|widget|other-news|news-list|lenta|feed|slider|carousel|banner|advert|comment|"
    r"share|social|breadcrumb|tags?\b|newsletter|subscribe", re.I)
# Блок автора: фото журналиста рядом с подписью. Это не фото статьи.
_AUTHOR_CLASS = re.compile(
    r"author|avatar|byline|writer|journalist|reporter|columnist|avtor|muellif|müəllif|yazar", re.I)
# Ссылка на страницу автора: /authors/alamda_nasib/, /avtor/ivanov, /muellif/...
_AUTHOR_LINK = re.compile(
    r"/(?:authors?|avtory?|muellif(?:ler)?|yazar(?:lar)?|columnists?|journalists?|writers?|reporters?)/"
    r"([^/?#]+)", re.I)
# Заголовок ленты других новостей после статьи: дальше в этом блоке фото не статьи.
_OTHER_NEWS = re.compile(
    r"^(?:digər|oxşar|bənzər|son|əlaqəli) xəbərlər|^mövzu(?:ya aid| ilə bağlı)|"
    r"^(?:другие|похожие|последние) новости|^новости по теме", re.I)
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_VOID_TAGS = {"br", "img", "hr", "input", "meta", "link", "source", "wbr", "area", "base", "col",
              "embed", "param", "track"}


class _BodyParser(HTMLParser):
    """Собирает абзацы <p> по блокам-родителям, чтобы найти блок с текстом статьи."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []   # (тег, номер блока или 0)
        self.blocks: dict[int, list[str]] = {}
        self.parents: dict[int, int] = {}        # блок -> внешний блок
        self.roots: set[int] = set()             # блоки <article> и <main>
        self.classes: dict[int, str] = {}        # блок -> его class (ищем соседние куски текста)
        self.chrome_blocks: set[int] = set()     # блоки внутри меню, подвала, боковой колонки
        self.media: list[tuple[int, str, str, int]] = []  # (блок, image|video, адрес, номер абзаца)
        self.media_alt: dict[int, str] = {}      # номер в media -> подпись alt картинки
        self.author_media: set[int] = set()      # номера в media внутри блока автора
        # Карточки других новостей: фото без ссылки, а под ним заголовок-ссылка на другую новость (Axar.az).
        self.card_media: set[int] = set()
        self._pending: list[int] = []            # фото после последнего настоящего текста
        self.author_names: set[str] = set()      # имена авторов: подпись рядом со ссылкой на автора
        self.author_slugs: set[str] = set()      # alamda_nasib из /authors/alamda_nasib/
        self._author = 0                         # глубина внутри блока автора
        self._author_at: list[int] = []
        self._last_line = ""
        self._chrome = 0                         # глубина внутри меню, подвала, боковой колонки
        self._chrome_at: list[int] = []          # глубины стека, где блок помечен по классу
        self._links: list[str] = []              # адреса открытых ссылок <a>
        self._next = 0
        self._skip = 0
        self._para: list[str] | None = None
        self._para_link = 0                      # сколько знаков абзаца внутри ссылок <a>
        self._lists: list[list] = []             # открытые <ol>/<ul>: [тег, номер пункта]
        self._li_bare = False                    # абзац пункта списка пока без текста, только «1.»
        # Текст вне <p>: строки, разделённые <br> и блоками. Нужен сайтам, где статья без абзацев <p>.
        self.loose: dict[int, list[str]] = {}
        self.loose_seq: dict[int, int] = {}
        self._line: list[str] = []
        self._line_link = 0
        self.seq = 0                             # сколько абзацев уже прочитано
        self.last_seq: dict[int, int] = {}       # блок -> номер его последнего абзаца

    def _block(self) -> int:
        for tag, block in reversed(self.stack):
            if block:
                return block
        return 0

    def _add_media(self, kind: str, url: str | None, alt: str = ""):
        if kind == "image" and self._links and not self._links[-1].lower().split("?")[0].endswith(
                (".jpg", ".jpeg", ".png", ".webp", ".avif")):
            return  # картинка-ссылка на другую страницу: карточка соседней новости
        if url and not self._chrome:
            if alt:
                self.media_alt[len(self.media)] = alt
            if self._author:
                self.author_media.add(len(self.media))
            if kind == "image":
                self._pending.append(len(self.media))
            self.media.append((self._block(), kind, url.strip(), self.seq))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "img":
            srcset = (a.get("data-srcset") or a.get("srcset") or "").split(",")[-1].split()
            self._add_media("image", a.get("data-src") or a.get("data-original") or a.get("src")
                            or (srcset[0] if srcset else ""), a.get("alt") or a.get("title") or "")
        elif tag in ("video", "iframe", "embed"):
            self._add_media("video", a.get("src") or a.get("data-src"))
            if tag == "video":
                self._add_media("image", a.get("poster"))
        elif tag == "source" and any(t == "video" for t, _ in self.stack):
            self._add_media("video", a.get("src"))
        elif tag == "blockquote" and "instagram-media" in (a.get("class") or ""):
            # Встроенный пост или ролик Instagram: сам плеер подгружается скриптом, берём ссылку.
            self._add_media("video", a.get("data-instgrm-permalink") or "")
        elif tag == "blockquote" and "tiktok-embed" in (a.get("class") or ""):
            self._add_media("video", a.get("cite") or "")
        if tag in _LINE_BREAKS:
            self._flush_line()
        if tag in _VOID_TAGS:
            if tag == "br" and self._para is not None:
                self._para.append(" ")
            return
        block = 0
        if tag in _BLOCK_TAGS:
            self._next += 1
            block = self._next
            self.parents[block] = self._block()
            self.classes[block] = " ".join((a.get("class") or "").split())
            if self._chrome:
                self.chrome_blocks.add(block)
            if tag in ("article", "main"):
                self.roots.add(block)
        self.stack.append((tag, block))
        if tag == "a":
            self._links.append(a.get("href") or "#")
            found = _AUTHOR_LINK.search(a.get("href") or "")
            if found:
                self.author_slugs.add(found.group(1))
                if self._last_line:
                    self.author_names.add(self._last_line)  # имя автора над ссылкой «Все материалы»
        if tag != "a" and _AUTHOR_CLASS.search((a.get("class") or "") + " " + (a.get("id") or "")):
            self._author += 1
            self._author_at.append(len(self.stack) - 1)
        if tag in _CHROME_TAGS:
            self._chrome += 1
        elif tag in ("div", "section", "ul", "ol", "aside") and _CHROME_CLASS.search(
                (a.get("class") or "") + " " + (a.get("id") or "")):
            self._chrome += 1
            self._chrome_at.append(len(self.stack) - 1)
        if tag in ("ol", "ul"):
            self._lists.append([tag, 0])
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag == "li" and not self._skip:
            # Пункт списка это абзац: топ фильмов, перечень мер. «1.» у нумерованного, «•» у обычного.
            self._flush()
            prefix = "• "
            if self._lists and self._lists[-1][0] == "ol":
                self._lists[-1][1] += 1
                prefix = f"{self._lists[-1][1]}. "
            self._para = [prefix]
            self._li_bare = True
        elif tag == "p" and not self._skip:
            if self._para is not None and self._li_bare:
                return  # <li><p>текст</p></li>: номер пункта остаётся в начале абзаца
            self._flush()
            self._para = []

    def _flush(self):
        if self._para is not None and not self._li_bare:
            text = clean_text("".join(self._para))
            # Абзац, который целиком (почти) ссылка, это карточка другой новости в ленте, а не текст статьи.
            if len(text) >= 2 and self._para_link < 0.6 * len(text):
                if len(text) >= 30:
                    self._pending = []
                self.seq += 1
                self.blocks.setdefault(self._block(), []).append(text)
                self.last_seq[self._block()] = self.seq
        self._para = None
        self._para_link = 0
        self._li_bare = False

    def _flush_line(self):
        text = clean_text("".join(self._line))
        if len(text) >= 2 and self._line_link < 0.6 * len(text):
            if len(text) >= 30:
                self._pending = []
            self.seq += 1
            self.loose.setdefault(self._block(), []).append(text)
            self.loose_seq[self._block()] = self.seq
        if text:
            self._last_line = text
        self._line = []
        self._line_link = 0

    def handle_endtag(self, tag):
        if tag in _VOID_TAGS:
            return
        if tag in _HEADINGS:
            self._heading_end()
        if tag in _LINE_BREAKS:
            self._flush_line()
        if tag in ("p", "li"):
            self._flush()
        for pos in range(len(self.stack) - 1, -1, -1):
            if self.stack[pos][0] == tag:
                for closed, _ in self.stack[pos:]:
                    if closed in _SKIP_TAGS:
                        self._skip -= 1
                    if closed in _CHROME_TAGS:
                        self._chrome -= 1
                    if closed == "a" and self._links:
                        self._links.pop()
                    if closed in ("p", "li"):
                        self._flush()
                    if closed in ("ol", "ul") and self._lists:
                        self._lists.pop()
                while self._chrome_at and self._chrome_at[-1] >= pos:
                    self._chrome_at.pop()
                    self._chrome -= 1
                while self._author_at and self._author_at[-1] >= pos:
                    self._author_at.pop()
                    self._author -= 1
                del self.stack[pos:]
                break

    def _heading_end(self):
        text = clean_text("".join(self._line))
        if not text:
            return
        if self._pending and self._line_link >= 0.6 * len(text):
            # Фото, а сразу под ним заголовок-ссылка: карточка другой новости.
            self.card_media.update(self._pending)
            self._pending = []
        if _OTHER_NEWS.search(text) and len(text) < 60:
            # «Digər xəbərlər»: всё дальше в блоке, где стоит заголовок, это лента других новостей.
            for pos in range(len(self.stack) - 1, -1, -1):
                if self.stack[pos][1]:
                    self._chrome += 1
                    self._chrome_at.append(pos)
                    break

    def handle_data(self, data):
        if self._para is not None and not self._skip:
            self._para.append(data)
            if data.strip():
                self._li_bare = False
            if self._links:
                self._para_link += len(data.strip())
        elif self._para is None and not self._skip and not self._chrome:
            self._line.append(data)
            if self._links:
                self._line_link += len(data.strip())


# Теги, на которых кончается строка текста вне <p>.
_LINE_BREAKS = {"br", "p", "div", "article", "section", "main", "td", "tr", "table", "li", "ul", "ol",
                "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "figure", "img", "iframe", "body"}

_VIDEO_HOSTS = ("youtube.com", "youtube-nocookie.com", "youtu.be", "vimeo.com", "rutube.ru",
                "ok.ru", "vk.com", "vkvideo.ru", "dailymotion.com", "facebook.com/plugins/video",
                "t.me", "tiktok.com", "instagram.com", "newstube.az")
_VIDEO_EXT = (".mp4", ".webm", ".m3u8", ".mov")
_JUNK_MEDIA = re.compile(
    r"logo|icon|avatar|sprite|banner|pixel|spacer|blank|emoji|counter|/ads?/|/adv/|advert|reklam|"
    r"share|_btn|btn_|button|print|whatsapp|telegram|facebook|twitter|social|rss|arrow|bullet|"
    r"placeholder|loading|loader|noimage|no-image|default[-_.]|/thunk_|/bnrs?/|/banners?/|/authors?/|/assets/images/|"
    # Фото авторов: /rover/profile_photos/ (Hearst: Road & Track, Car and Driver), headshot, byline.
    r"profile[-_]?(?:photo|pic|image)s?|/profiles?/|headshot|byline|/contributors?/|"
    r"(?<!\d)(?:300x250|300x600|728x90|970x90|970x250|240x400|160x600|468x60|320x50|320x100)(?!\d)", re.I)


def is_junk_media(url: str) -> bool:
    """Значки, кнопки «поделиться», реклама, фото авторов: не фото статьи."""
    return bool(_JUNK_MEDIA.search(url))
MEDIA_LIMIT = 30


# Папки с размерами одного и того же фото: /resize/, /thumbs/large/, /thumbnail/cover/, /250/, /660x390/.
_SIZE_SEGMENT = re.compile(
    r"(?:resize|resized|\w*thumbs?|\w*thumbnails?|small|medium|big|large|original|full|cache|"
    r"aspect|cover|crop|cropped|preview|mobile|desktop|[wh]\d{2,4}|\d{2,4}x\d{2,4}|\d{2,4}x|x\d{2,4})$", re.I)
_SIZE_SUFFIX = re.compile(r"(?:[-_](?:\d{2,4}x\d{2,4}|small|medium|large|thumb)|:\d{2,4})$", re.I)
# Копия фото для соцсетей рядом с самим фото: thumbsharing.jpg и thumb.jpg, photo-og.jpg и photo.jpg.
_SHARE_STEM = re.compile(r"[-_]?(?:sharing|share|social|og|fb)$", re.I)
_BIG_HINT = re.compile(r"/(?:big|large|original|full|cover)/|/(?:l|xl|xxl)-[^/]+$", re.I)
# Размер приставкой к имени файла: l-intro-123.jpg и intro-123.jpg (Carscoops).
_SIZE_PREFIX = re.compile(r"^(?:xxs|xs|s|m|l|xl|xxl)-(?=[^-]+-)", re.I)


def _size_segment(seg: str) -> bool:
    if _SIZE_SEGMENT.fullmatch(seg):
        return True
    # Ширина в пикселях (250, 1200), но не год (2026) и не день или месяц (02, 12).
    return seg.isdigit() and len(seg) in (3, 4) and not re.fullmatch(r"(?:19|20)\d\d", seg)


def _image_key(url: str) -> tuple:
    parts = urlsplit(url)
    folder, _, name = parts.path.lower().rpartition("/")
    stem = _SIZE_PREFIX.sub("", _SIZE_SUFFIX.sub("", name.rsplit(".", 1)[0]))
    stem = _SHARE_STEM.sub("", stem) or stem
    return parts.netloc.lower(), "/".join(s for s in folder.split("/") if s and not _size_segment(s)), stem


def _is_share_copy(url: str) -> bool:
    name = urlsplit(url).path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return bool(_SHARE_STEM.search(name)) and bool(_SHARE_STEM.sub("", name))


def dedupe_images(items: list[dict]) -> list[dict]:
    """Одно и то же фото в разных размерах (resize/big, -300x200) оставляем один раз: крупное, на месте первого."""
    best: dict[tuple, int] = {}
    for n, item in enumerate(items):
        if item.get("type") != "image":
            continue
        key = _image_key(item["url"])
        if key not in best:
            best[key] = n
        elif _BIG_HINT.search(item["url"]) and not _BIG_HINT.search(items[best[key]]["url"]):
            best[key] = n
        elif _is_share_copy(items[best[key]]["url"]) and not _is_share_copy(item["url"]):
            best[key] = n  # копия для соцсетей бывает с логотипом и надписями: берём само фото
    first_pos = {}
    for n, item in enumerate(items):
        if item.get("type") == "image":
            first_pos.setdefault(_image_key(item["url"]), n)
    result = []
    for n, item in enumerate(items):
        if item.get("type") != "image":
            result.append(item)
        elif n == first_pos[_image_key(item["url"])]:
            result.append(items[best[_image_key(item["url"])]])
    return result


def _clean_media(found, base_url: str) -> list[dict]:
    """Абсолютные адреса без повторов, значков и рекламы. Сами файлы не скачиваются."""
    result, seen = [], set()
    for kind, url in found:
        if not url or url.startswith("data:"):
            continue
        url = urljoin(base_url, url)
        path = urlsplit(url).path.lower()
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        if kind == "video":
            if not (any(host in url for host in _VIDEO_HOSTS) or path.endswith(_VIDEO_EXT)):
                continue  # посторонние iframe: реклама, виджеты, счётчики
        elif path.endswith((".svg", ".gif", ".ico")) or is_junk_media(url):
            continue
        seen.add(url)
        result.append({"type": kind, "url": url})
    return dedupe_images(result)[:MEDIA_LIMIT]


def _jsonld_media(node: dict):
    for key, kind in (("image", "image"), ("video", "video")):
        stack = [node.get(key)]
        while stack:
            value = stack.pop()
            if isinstance(value, str):
                yield kind, value
            elif isinstance(value, list):
                stack.extend(value)
            elif isinstance(value, dict):
                stack.extend([value.get("url"), value.get("contentUrl"), value.get("embedUrl")])


def _norm_name(value: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", value.lower()).split())


def _norm_slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def _author_names(meta: "_MetaParser") -> set[str]:
    """Имена авторов из meta author и JSON-LD author: фото с такой подписью alt это фото автора."""
    names = set()
    for key in ("author", "article:author", "twitter:creator"):
        value = meta.meta.get(key) or ""
        if value and not value.startswith(("http://", "https://", "@")):
            names.add(_norm_name(value))
    for node in _jsonld_articles(meta.jsonld):
        stack = [node.get("author")]
        while stack:
            value = stack.pop()
            if isinstance(value, list):
                stack.extend(value)
            elif isinstance(value, dict) and isinstance(value.get("name"), str):
                names.add(_norm_name(value["name"]))
            elif isinstance(value, str):
                names.add(_norm_name(value))
    return names


def article_content(html: str, base_url: str = "", limit: int = 30000) -> tuple[str, list[dict]]:
    """Полный текст статьи (абзацы через перевод строки) и её фото и видео.

    Текст берётся из articleBody в JSON-LD, иначе из блока страницы с наибольшим
    объёмом текста в абзацах <p>. Фото и видео собираются из того же блока статьи,
    из JSON-LD и из Open Graph. Сохраняются только адреса, не сами файлы.
    """
    meta = _MetaParser()
    try:
        meta.feed(html)
    except Exception:
        pass
    parser = _BodyParser()
    try:
        parser.feed(html)
        parser._flush()
    except Exception:
        pass
    text, found = "", []
    for key in ("og:image", "og:video", "og:video:url", "og:video:secure_url"):
        if meta.meta.get(key):
            found.append(("video" if "video" in key else "image", meta.meta[key]))
    for node in _jsonld_articles(meta.jsonld):
        body = node.get("articleBody")
        if not text and isinstance(body, str) and len(clean_text(body)) >= 200:
            parts = [clean_text(part) for part in re.split(r"(?:\r?\n)+|</p>", body)]
            text = "\n".join(part for part in parts if part)
        found.extend(_jsonld_media(node))
    title = meta.meta.get("og:title") or meta.title
    parser._flush_line()

    def choose(blocks: dict[int, list[str]]) -> int | None:
        # Блок с текстом статьи: самый большой из тех, где после чистки осталось 200 знаков.
        # Самый большой блок бывает лентой других новостей, которая вся уходит в чистке.
        ranked = sorted(blocks, key=lambda block: sum(len(p) for p in blocks[block]), reverse=True)
        for block in ranked[:8]:
            if len("\n".join(clean_paragraphs(blocks[block], title))) >= 200:
                return block
        return None

    blocks, last_seq = parser.blocks, parser.last_seq
    best = choose(blocks)
    if best is None and not text and choose(parser.loose) is not None:
        # Статья без абзацев <p>: текст лежит строками через <br> прямо в блоке.
        blocks, last_seq = parser.loose, parser.loose_seq
        best = choose(blocks)
    if best is None and blocks:
        best = max(blocks, key=lambda block: sum(len(p) for p in blocks[block]))
    parts = [best] if best is not None else []
    if best is not None and blocks is parser.blocks and parser.classes.get(best):
        # Текст разбит на соседние блоки с тем же классом, а между ними фото (Haqqin.az:
        # несколько <div class="block-text"> подряд). Берём все такие куски по порядку.
        parent, cls = parser.parents.get(best, 0), parser.classes[best]
        parts = sorted(b for b in blocks if b == best or (
            parser.parents.get(b, 0) == parent and parser.classes.get(b) == cls
            and b not in parser.chrome_blocks))
    if best is not None:
        if not text:
            text = "\n".join(p for b in parts for p in blocks[b])
        # Корень статьи: ближайший <article> или <main> над блоком с текстом, иначе внешний блок.
        chain = [best]
        while parser.parents.get(chain[-1]):
            chain.append(parser.parents[chain[-1]])
        root = next((b for b in chain if b in parser.roots), chain[1] if len(chain) > 1 else best)

        def inside(block: int) -> bool:
            while block:
                if block == root:
                    return True
                block = parser.parents.get(block, 0)
            return False

        def under_text(block: int) -> bool:
            while block:
                if block in parts:
                    return True
                block = parser.parents.get(block, 0)
            return False

        # После конца текста вне блока статьи часто идёт лента карточек «другие новости»:
        # если там три фото и больше, это не фото статьи, а одно-два фото оставляем.
        text_end = max(last_seq.get(b, 0) for b in parts)
        names = _author_names(meta) | {_norm_name(n) for n in parser.author_names}
        names.discard("")
        slugs = {_norm_slug(s) for s in parser.author_slugs}
        slugs = {s for s in slugs if len(s) >= 4}

        def author_photo(n: int, url: str) -> bool:
            if n in parser.author_media or _norm_name(parser.media_alt.get(n, "")) in names:
                return True
            stem = _norm_slug(urlsplit(url).path.rsplit("/", 1)[-1].rsplit(".", 1)[0])
            return any(slug in stem for slug in slugs)

        ours = [(kind, url, seq >= text_end and not under_text(block))
                for n, (block, kind, url, seq) in enumerate(parser.media)
                if inside(block) and n not in parser.card_media
                and not (kind == "image" and author_photo(n, url))]
        cards = sum(1 for kind, _, after in ours if after and kind == "image") >= 3
        found.extend((kind, url) for kind, url, after in ours if not (cards and after))
    text = "\n".join(clean_paragraphs(text.split("\n"), title))
    if len(text) < 200:
        return "", []
    return text[:limit], _clean_media(found, base_url)


def article_body(html: str, limit: int = 30000) -> str:
    """Только текст статьи. См. article_content."""
    return article_content(html, "", limit)[0]


def feed_media(value: str | None, base_url: str = "") -> list[dict]:
    """Фото и видео из поля ленты с полным текстом."""
    if not value:
        return []
    found = []
    for tag, attrs in re.findall(r"<(img|iframe|video|source|embed)\b([^>]*)>", value, flags=re.I):
        match = re.search(r"""\b(?:data-src|src)\s*=\s*["']([^"']+)""", attrs, flags=re.I)
        if match:
            found.append(("image" if tag.lower() == "img" else "video", match.group(1)))
    return _clean_media(found, base_url)


def feed_body(value: str | None, limit: int = 30000) -> str:
    """Полный текст из поля ленты (content:encoded, turbo:content, yandex:full-text)."""
    if not value:
        return ""
    value = re.sub(r"<(header|figure|script|style)\b.*?</\1\s*>", " ", value, flags=re.S | re.I)
    if "<p" in value.lower():
        paras = [clean_text(part) for part in re.split(r"</p\s*>|<br\s*/?>\s*<br\s*/?>", value, flags=re.I)]
    else:
        paras = [clean_text(part) for part in re.split(r"(?:\r?\n)+", value)]
    text = "\n".join(clean_paragraphs(paras))
    return text[:limit] if len(text) >= 200 else ""


class Robots:
    """Правила robots.txt по сайтам. Запрещённые адреса сборщик не запрашивает."""

    def __init__(self, client, user_agent: str):
        self.client, self.agent = client, user_agent
        self.cache: dict[str, urllib.robotparser.RobotFileParser | bool] = {}

    def _load(self, origin: str):
        try:
            resp = self.client.get(origin + "/robots.txt")
        except Exception:
            return True  # robots.txt недоступен: ограничений не знаем, считаем разрешённым
        if resp.status_code in (401, 403):
            return False
        if resp.status_code != 200:
            return True
        parser = urllib.robotparser.RobotFileParser()
        parser.parse(resp.text.splitlines())
        return parser

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self.cache:
            self.cache[origin] = self._load(origin)
        rules = self.cache[origin]
        if isinstance(rules, bool):
            return rules
        return rules.can_fetch(self.agent, url)

    def sitemaps(self, url: str) -> list[str]:
        parts = urlsplit(url)
        self.allowed(url)
        rules = self.cache.get(f"{parts.scheme}://{parts.netloc}")
        if isinstance(rules, bool) or rules is None:
            return []
        return list(rules.site_maps() or [])
