"""Нормализация ссылок и заголовков, определение языка, рубрики, slug."""
import hashlib
import html
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PREFIXES = ("utm_",)
TRACKING_PARAMS = {"fbclid", "gclid", "yclid", "ref", "from", "source", "amp"}

_TAG_RE = re.compile(r"<[^>]+>")
_INLINE_RE = re.compile(r"</?(b|i|u|em|strong|a|span|small|sup|sub|mark|font)\b[^>]*>", re.I)
_CODE_RE = re.compile(r"<(script|style)\b.*?</\1\s*>", re.S | re.I)
_SPACE_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[a-zа-яёəğıöşüç0-9]+")

# Буквы азербайджанской латиницы и турецкого, которых нет в русском тексте.
_AZ_LETTERS = set("əğıöşüçƏĞİÖŞÜÇ")
LANGS = ("ru", "az")

STOP_WORDS = {
    "этот", "этого", "также", "после", "будет", "будут", "были", "было", "может",
    "более", "менее", "новый", "новая", "новые", "года", "году", "видео", "фото",
    "обновлено", "заявил", "заявила", "сообщил", "сообщили", "стало", "стали",
    # азербайджанские
    "olub", "olan", "olar", "edib", "edir", "edən", "üçün", "ilə", "daha", "kimi",
    "bildirib", "deyib", "açıqlayıb", "olunub", "olunur", "edilib", "edilir", "foto",
    "video", "yeni", "yenilənib", "barədə", "sonra", "əvvəl", "qədər", "üzrə", "bütün",
}

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya",
    "ə": "e", "ğ": "g", "ı": "i", "ö": "o", "ş": "sh", "ü": "u", "ç": "ch",
}

# Ключевые слова в рубриках источника и в адресах -> наша рубрика.
_RUBRIC_KEYWORDS = [
    ("sport", ("спорт", "футбол", "sport", "football", "idman", "futbol")),
    ("proisshestviya", ("происшеств", "крими", "чп", "incident", "accident", "hadis", "kriminal")),
    ("ekonomika", ("эконом", "бизнес", "финанс", "econom", "business", "finance", "энерг",
                   "iqtisad", "biznes", "maliyy")),
    ("politika", ("полит", "politic", "власть", "official", "официал", "siyas", "rəsmi", "resmi")),
    ("kultura", ("культур", "cultur", "шоу", "искусств", "show", "mədəniyy", "medeniyy", "incəsən")),
    ("nauka", ("наук", "технолог", "science", "tech", "hi-tech", "elm", "texnolog")),
    ("internet", ("интернет", "internet", "соцсет", "it")),
    ("avto", ("авто", "auto", "avto")),
    ("obshestvo", ("общест", "society", "social", "социум", "здоров", "образован",
                   "cəmiyy", "cemiyy", "sosial", "səhiyy", "sehiyy", "təhsil", "tehsil")),
]


def clean_text(value: str | None) -> str:
    """Убирает HTML-разметку и лишние пробелы. Результат безопасен как простой текст."""
    if not value:
        return ""
    # Строчные теги (<b>, <a>, <span>) убираем без пробела, чтобы не отрывать от слов знаки препинания.
    value = _INLINE_RE.sub("", _CODE_RE.sub(" ", value))
    text = html.unescape(_TAG_RE.sub(" ", value))
    return _SPACE_RE.sub(" ", text).strip()


def make_summary(value: str | None, limit: int = 300) -> str:
    """Короткий анонс не длиннее limit знаков, обрезанный по границе слова."""
    text = clean_text(value)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",.;:-– ")
    return cut + "…"


def canonical_url(url: str) -> str:
    """Приводит ссылку к каноническому виду: без трекинговых параметров и якорей."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    host = parts.netloc.lower()
    if host.startswith("m."):
        host = host[2:]
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith(TRACKING_PREFIXES) and k.lower() not in TRACKING_PARAMS
    ]
    path = re.sub(r"/amp/?$", "/", parts.path) or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunsplit(("https", host, path, urlencode(query), ""))


def _norm(text: str) -> str:
    """Нижний регистр с учётом азербайджанской İ, «ё» приравнивается к «е»."""
    return text.replace("İ", "i").lower().replace("\u0307", "").replace("ё", "е")


def title_tokens(title: str) -> set[str]:
    """Значимые слова заголовка в грубо усечённой форме (замена стеммингу)."""
    tokens = set()
    for word in _WORD_RE.findall(_norm(title)):
        if word.isdigit():
            tokens.add(word)
        elif len(word) >= 4 and word not in STOP_WORDS:
            tokens.add(word[:6])
    return tokens


def title_hash(title: str) -> str:
    """Хеш нормализованного заголовка: ловит ту же новость по другой ссылке."""
    norm = " ".join(_WORD_RE.findall(_norm(title)))
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()


def similarity(a: set[str], b: set[str]) -> float:
    """Коэффициент Жаккара двух наборов слов."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def text_lang(text: str) -> str:
    """Язык текста: 'ru' (кириллица без азербайджанских букв), 'az' (латиница
    с азербайджанскими буквами) или пустая строка, если это ни то ни другое."""
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) < 5:
        return ""
    az_letters = sum(1 for ch in letters if ch in _AZ_LETTERS)
    cyrillic = sum(1 for ch in letters if "а" <= ch.lower() <= "я" or ch.lower() == "ё")
    if not az_letters and cyrillic / len(letters) >= 0.6:
        return "ru"
    latin = az_letters + sum(1 for ch in letters if ch.isascii())
    if az_letters and latin / len(letters) >= 0.6:
        return "az"
    return ""


def is_russian(text: str) -> bool:
    """True, если текст написан по-русски."""
    return text_lang(text) == "ru"


def is_lang(text: str, lang: str) -> bool:
    return text_lang(text) == lang


def detect_rubric(categories: list[str], url: str = "") -> str:
    """Подбирает рубрику по рубрикам источника и адресу статьи."""
    haystacks = [_norm(c) for c in categories if c]
    path = urlsplit(url).path.lower()
    for slug, keywords in _RUBRIC_KEYWORDS:
        for hay in haystacks:
            if any(k in hay for k in keywords if len(k) > 2):
                return slug
    segments = [s for s in path.split("/") if s]
    for slug, keywords in _RUBRIC_KEYWORDS:
        if any(seg.startswith(k) for seg in segments for k in keywords if len(k) > 3):
            return slug
    return "raznoe"


def slugify(title: str, limit: int = 70) -> str:
    """Адрес из заголовка: транслитерация в латиницу, слова через дефис."""
    out = []
    for ch in _norm(title):
        if ch in _TRANSLIT:
            out.append(_TRANSLIT[ch])
        elif ch.isascii() and ch.isalnum():
            out.append(ch)
        else:
            out.append("-")
    slug = re.sub(r"-+", "-", "".join(out)).strip("-")
    if len(slug) > limit:
        slug = slug[:limit].rsplit("-", 1)[0]
    return slug or "novost"


# Строки, которые сайты вставляют в текст статьи, но к самой статье они не относятся.
_JUNK_PARA = [re.compile(p, re.I) for p in (
    r"^(читайте|смотрите)\s+(также|ещё|еще|нас|новости)\b",
    r"^(həmçinin|hemcinin|ətraflı|etrafli)\s+(oxu|bax)",
    r"^(oxu|bax|читать|read more)\s*[:：]",
    r"подписывайтесь|подпишитесь|присоединяйтесь к нам|abunə ol|abune ol|bizi\s+.{0,40}izləyin|"
    r"(telegram|телеграм|whatsapp|instagram|youtube)[- ]?(канал|kanal|səhifə)",
    r"^(фото|видео|foto|video|photo|fotolar|источник фото|фотограф|fotoqraf)\s*[:：/]",
    r"^©",
    r"^(автор|авторы|müəllif|muellif|redaktor|редактор|author)\s*:?\s*$",
    r"^(реклама|reklam|advertisement|sponsored)\s*:?\s*$",
    r"^(поделиться|paylaş|share)\b",
    r"^(автор|müəllif|muellif|author)\s*:\s*\S",
    r"^(информационная поддержка|informasiya dəstəyi|media dəstəyi)",
)]
# Подпись WordPress в ленте: «Сообщение … появились сначала на Зеркало.az.», «The post … appeared first on …».
_JUNK_ANYWHERE = re.compile(
    r"(появил[аио]?с[ья]|appeared)\s+(сначала|first)\s+(на|on)\s|https?://t\.co/|pic\.twitter\.com", re.I)
_TWEET_SIGNATURE = re.compile(r"^[—–-]\s*.{0,80}\(@\w+\)")
_DOMAIN = re.compile(r"\b[\w-]+\.(?:az|com|ru|net|org|info|news|tv)\b", re.I)
_END_PUNCT = tuple(".!?…»\"”):;")
_AUTHOR_WORD = re.compile(r"^(автор|müəllif|muellif|author)\s*:?\s*$", re.I)


def is_junk_paragraph(text: str) -> bool:
    """Подпись, реклама, «читайте также», приглашение в соцсети, а не текст статьи."""
    text = text.strip()
    if not any(ch.isalnum() for ch in text):  # разделители «***», «---»
        return True
    if _JUNK_ANYWHERE.search(text) or _TWEET_SIGNATURE.search(text):
        return True
    if len(text) > 160:
        return False
    if any(p.search(text) for p in _JUNK_PARA):
        return True
    # Короткая строка с адресом сайта и без точки: «İş elanları - azvak.az», «Фото: Oxu.az».
    return len(text.split()) <= 8 and bool(_DOMAIN.search(text)) and not text.endswith(_END_PUNCT)


def _is_tail_word(text: str) -> bool:
    """Одно-три слова без знака в конце: имя автора или обрывок меню под статьёй."""
    words = text.split()
    return len(words) <= 3 and not text.endswith(_END_PUNCT) and not any(ch.isdigit() for ch in text)


_LEADING_URL = re.compile(r"^(?:https?://\S+\s+)+(?=\S)")


def _strip_title_prefix(para: str, title: str) -> str:
    """«Заголовок - ФОТО 12 декабря в Майами…» в одном абзаце: заголовок отрезаем, если дальше есть текст."""
    words, head = para.split(), title.split()
    if not head or len(words) <= len(head) + 5:
        return para
    if _norm(" ".join(words[:len(head)])).strip(" .") != _norm(title).strip(" ."):
        return para
    return " ".join(words[len(head):])


def _letters(text: str) -> str:
    return re.sub(r"[^\w]+", "", _norm(text))


def missing_lead(summary: str, paragraphs: list[str], title: str = "") -> str:
    """Анонс из ленты, которого нет в тексте статьи, или пустая строка.

    Многие сайты (Haqqin.az и др.) ставят жирный лид отдельно от абзацев статьи, и он не попадает
    в сохранённый текст. Анонс из ленты обычно и есть этот лид: возвращаем его, если он целый
    (не обрезан многоточием), не повторяет заголовок и его начала нет в тексте.
    """
    summary = " ".join((summary or "").split())
    if len(summary) < 60 or summary.endswith(("…", "...")) or is_junk_paragraph(summary):
        return ""
    head = _letters(summary)[:60]
    if not head or head == _letters(title)[:60]:
        return ""
    return "" if head in _letters(" ".join(paragraphs[:3])) else summary


def clean_paragraphs(paragraphs: list[str], title: str = "") -> list[str]:
    """Абзацы статьи без лишнего: подписей, рекламы, ссылок на соцсети, повторов и заголовка."""
    result: list[str] = []
    skip_next = False
    for para in paragraphs:
        # Адрес статьи, приклеенный к началу абзаца (так бывает в лентах с полным текстом).
        para = _LEADING_URL.sub("", para.strip())
        if not para:
            continue
        if not result and title:
            para = _strip_title_prefix(para, title)
        if skip_next:  # имя после отдельной строки «Автор»
            skip_next = False
            if _is_tail_word(para):
                continue
        if _AUTHOR_WORD.match(para):
            skip_next = True
            continue
        if is_junk_paragraph(para) or (result and para == result[-1] and len(para) < 60):
            continue
        if not result and title and _norm(para).strip(" .") == _norm(title).strip(" ."):
            continue  # первый абзац повторяет заголовок
        result.append(para)
    # Хвост из одиночных слов после текста: автор («Əli Babayev»), рубрика («Mətləb»).
    for _ in range(2):
        if len(result) > 1 and _is_tail_word(result[-1]):
            result.pop()
    return result
