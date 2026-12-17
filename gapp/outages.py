"""Плановые отключения света, воды и газа в Баку: распознавание заметок и таблица outages.

После каждого обхода лент сборщик просматривает свежие заметки всех источников. Заметка об
отключении узнаётся по заголовку («işıq olmayacaq», «su kəsiləcək», «отключат электричество»...).
Из текста достаются:
- дата: регулярными выражениями («29 dekabr», «dekabrın 29-da», «29.12.2026», «bu gün», «sabah»);
  если даты в заметке расходятся, запись помечается спорной (disputed);
- часы: «09:00-dan 12:00-dək», «с 10:00 до 14:00», «saat 10-dan 14-dək»;
- район и посёлок: по справочнику gapp/places.yaml; заметки без места в Баку пропускаются;
- улицы, дома и причина: Claude Haiku (если на сервере есть ANTHROPIC_API_KEY), иначе простыми
  правилами. Улица, которой нет в тексте заметки, отбрасывается: модель не может её выдумать.
Одно объявление выходит на нескольких сайтах, поэтому записи склеиваются по услуге, дате,
району и совпадению посёлка или улиц; у записи хранится список всех заметок-источников.

Проверка на сервере:
  python -m gapp.outages               что уже в таблице (ближайшие дни)
  python -m gapp.outages --scan 7      что нашлось бы в заметках за 7 дней, без записи в базу
  python -m gapp.outages --scan 7 --ai то же, улицы разбирает Claude (тратит запросы)
  python -m gapp.outages --rebuild 14  очистить таблицу и заново разобрать заметки за 14 дней
"""
import json
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import anthropic

from . import config, places, streets as street_index
from .places import fold
from .textutil import slugify

log = logging.getLogger("gapp.outages")

TZ = timezone(timedelta(hours=4))            # Баку, без перехода на летнее время
LOOKBACK_DAYS = 3                            # заметки старше не разбираем в обычном обходе
BODY_WAIT_MINUTES = 30                       # столько ждём полный текст, потом берём анонс
EXCERPT = 600                                # сколько знаков текста участка храним в note

SERVICES = ("isiq", "su", "qaz")
SERVICE_NAMES = {
    "az": {"isiq": "İşıq", "su": "Su", "qaz": "Qaz"},
    "ru": {"isiq": "Свет", "su": "Вода", "qaz": "Газ"},
}

# --- Распознавание по заголовку (свёрнутый текст: ə→e, ı→i, ş→s ...) -----------------------------

_SERVICE_AZ = {
    "isiq": re.compile(r"(?<!\w)(isiq\w*|elektrik\w*|enerji\w*)"),
    "qaz": re.compile(r"(?<!\w)qaz(in|i|la)?(?!\w)|qaz techizat"),
    "su": re.compile(r"(?<!\w)(su|suyu|suyun|icmeli su)(?!\w)|su techizat"),
}
_VERB_AZ = re.compile(
    r"olmayacaq|olmayacak|kesilecek|kesilib|kesildi|kesilir|kesilme|kesinti|verilmeyecek|verilmir|"
    r"fasile|mehdudlasdirila|mehdudiyyet|dayandirila|problem|xeberdarlig|sondurul")
_SERVICE_RU = {
    "isiq": re.compile(r"(?<!\w)свет(?!оф)|электр"),
    "qaz": re.compile(r"(?<!\w)газ(а|у|ом|е)?(?!\w)|газоснабж|подач\w* газа"),
    "su": re.compile(r"(?<!\w)вод(а|ы|у|ой|е)(?!\w)|водоснабж"),
}
_VERB_RU = re.compile(r"отключ|не будет|перебо|прекращ|огранич|без (света|газа|воды)|нет (света|газа|воды)")
# Не плановые отключения, а долги, тарифы и т. п.
_EXCLUDE = re.compile(r"borc|долг|tarif|тариф|qiymet|цен[аы]|oğurla|ogurla|краж")


def services_in_title(title: str) -> list[str]:
    """Услуги, об отключении которых говорит заголовок (пустой список, если заметка не об этом)."""
    t = fold(title)
    if _EXCLUDE.search(t):
        return []
    found = []
    if _VERB_AZ.search(t):
        found += [s for s, rx in _SERVICE_AZ.items() if rx.search(t)]
    if _VERB_RU.search(t):
        found += [s for s, rx in _SERVICE_RU.items() if rx.search(t) and s not in found]
    return [s for s in SERVICES if s in found]


# --- Даты --------------------------------------------------------------------------------------------

_MONTHS = [
    (1, r"yanvar\w*|январ\w*"), (2, r"fevral\w*|феврал\w*"), (3, r"mart\w*|март\w*"),
    (4, r"aprel\w*|апрел\w*"), (5, r"may(?:in|da|dan)?|ма[йя]"), (6, r"iyun\w*|июн\w*"),
    (7, r"iyul\w*|июл\w*"), (8, r"avqust\w*|август\w*"), (9, r"sentyabr\w*|сентябр\w*"),
    (10, r"oktyabr\w*|октябр\w*"), (11, r"noyabr\w*|ноябр\w*"), (12, r"dekabr\w*|декабр\w*"),
]
_MONTH_ALT = "|".join(f"(?:{rx})" for _, rx in _MONTHS)
_MONTH_RES = [(n, re.compile(rf"^(?:{rx})$")) for n, rx in _MONTHS]
_SUFFIX = r"(?:-?(?:da|de|dan|den|u|i|si|su|ci|cu|ı|го|е|я)\b)?"
# «29 dekabr», «15-17 dekabr», «6 martda», «29 декабря»
_DATE_DM = re.compile(rf"(?<![\d.:])(\d{{1,2}}){_SUFFIX}(?:\s*[-–]\s*(\d{{1,2}}){_SUFFIX})?\s+({_MONTH_ALT})(?!\w)")
# «dekabrın 29-da», «dekabrın 15-dən 17-dək»
_DATE_MD = re.compile(
    rf"(?<!\w)({_MONTH_ALT})\s+(\d{{1,2}})(?![\d:.])-?\w*(?:\s+(\d{{1,2}})-?(?:dek|dak|ne|e|a|ye|ya)\b)?")
# «29.12.2026»
_DATE_NUM = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?![\d.])")
_TODAY = re.compile(r"(?<!\w)(bu gun|bugun|сегодня)(?!\w)")
_TOMORROW = re.compile(r"(?<!\w)(sabah|завтра)(?!\w)")


def _month(word: str) -> int | None:
    for n, rx in _MONTH_RES:
        if rx.match(word):
            return n
    return None


def _make_date(day: int, month: int, pub: date, year: int | None = None) -> date | None:
    try:
        if year:
            return date(year if year > 99 else 2000 + year, month, day)
        d = date(pub.year, month, day)
    except ValueError:
        return None
    if d < pub - timedelta(days=60):
        d = d.replace(year=d.year + 1)
    elif d > pub + timedelta(days=300):
        d = d.replace(year=d.year - 1)
    return d


def find_dates(text: str, pub: date) -> list[tuple[date, date]]:
    """Явные даты в тексте: [(начало, конец)]. Слишком далёкие от публикации отбрасываются."""
    t = fold(text)
    out: list[tuple[int, date, date]] = []
    for m in _DATE_DM.finditer(t):
        month = _month(m.group(3))
        start = month and _make_date(int(m.group(1)), month, pub)
        end = month and m.group(2) and _make_date(int(m.group(2)), month, pub)
        if start:
            out.append((m.start(), start, end if end and end >= start else start))
    for m in _DATE_MD.finditer(t):
        month = _month(m.group(1))
        start = month and _make_date(int(m.group(2)), month, pub)
        end = month and m.group(3) and _make_date(int(m.group(3)), month, pub)
        if start and not any(abs(pos - m.start()) < 3 for pos, _, _ in out):
            out.append((m.start(), start, end if end and end >= start else start))
    for m in _DATE_NUM.finditer(t):
        d = _make_date(int(m.group(1)), int(m.group(2)), pub, int(m.group(3)))
        if d:
            out.append((m.start(), d, d))
    out.sort(key=lambda item: item[0])
    result = []
    for _, start, end in out:
        if pub - timedelta(days=2) <= start <= pub + timedelta(days=31) and (start, end) not in result:
            result.append((start, end))
    return result


def relative_day(text: str, pub: date) -> date | None:
    t = fold(text)
    if _TOMORROW.search(t):
        return pub + timedelta(days=1)
    if _TODAY.search(t):
        return pub
    return None


# --- Часы --------------------------------------------------------------------------------------------

_TIME = re.compile(r"(?<![\d.:])([01]?\d|2[0-4])[:.]([0-5]\d)(?![\d])")
_BETWEEN = re.compile(
    r"^[\s\-–—]*(?:-?(?:dan|den|tan|ten)\b)?[\s\-–—]*(?:ile|ilə|до|по|qeder|kimi|saat|-|–|—|\s)*$")
_HOURS_ONLY = re.compile(
    r"saat\s*(\d{1,2})\s*-?\s*(?:dan|den|tan|ten)\s+(\d{1,2})\s*-?\s*(?:dek|dak|e|a|ye|ya|ne)\b"
    r"|(?<!\w)с\s*(\d{1,2})\s*до\s*(\d{1,2})\s*час")


_EDGE = re.compile(r"(?:saat\s*)?(?<![\d.:])(\d{1,2})(?:[:.](\d{2}))?\s*-?\s*(dan|den|tan|ten|dek|dak|a qeder|e qeder|ye qeder|ya qeder)\b")


def find_times(text: str) -> list[tuple[str, str]]:
    """Промежутки времени в тексте: [(начало, конец)], конец может быть пустым."""
    t = _DATE_NUM.sub(lambda m: " " * len(m.group(0)), fold(text))
    tokens = [(m.start(), m.end(), f"{int(m.group(1)):02d}:{m.group(2)}") for m in _TIME.finditer(t)]
    pairs, used = [], set()
    for i in range(len(tokens) - 1):
        a, b = tokens[i], tokens[i + 1]
        between = t[a[1]:b[0]]
        if i not in used and len(between) <= 20 and _BETWEEN.match(between):
            pairs.append((a[2], b[2]))
            used.update((i, i + 1))
    for m in _HOURS_ONLY.finditer(t):
        h1, h2 = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        if int(h1) <= 24 and int(h2) <= 24:
            pairs.append((f"{int(h1):02d}:00", f"{int(h2):02d}:00"))
    if pairs:
        return pairs
    # «saat 10:00-dan ... dekabrın 10-u saat 18:00-dək», «saat 10-dan»: начало и конец по окончаниям.
    start = end = ""
    for m in _EDGE.finditer(t):
        hour = f"{int(m.group(1)):02d}:{m.group(2) or '00'}"
        if int(m.group(1)) > 24:
            continue
        if re.match(r"(dan|den|tan|ten)", m.group(3)) and not start:
            start = hour
        elif not re.match(r"(dan|den|tan|ten)", m.group(3)) and start and not end:
            end = hour
    if start:
        return [(start, end)]
    return [(tok[2], "") for tok in tokens][:1]


# --- Ведомство, вид, причина, улицы без модели --------------------------------------------------------

def find_agency(text: str, service: str) -> str:
    t = fold(text)
    if service == "isiq" and re.search(r"azerisiq|азеришыг|азеришиг|azerishiq", t):
        return "Azərişıq"
    if service == "qaz" and re.search(r"azeriqaz|азеригаз|azerigaz", t):
        return "Azəriqaz İB"
    if service == "su":
        if re.search(r"azersu|азерсу", t):
            return "Azərsu"
        if re.search(r"su techizati xidmet|su ehtiyatlari|adsea|служб\w* водоснабж|агентств\w* водных ресурс", t):
            return "Su Təchizatı Xidməti (ADSEA)"
    return ""


_EMERGENCY = re.compile(
    r"qeza|авари|kesildi|kesilib|qalib|qaldi|yaranib|осталс|остались|отключили|прорыв|sizma|утечк")


def find_kind(title: str) -> str:
    """Авария, если о ней говорит заголовок (или он в прошедшем времени: «qaz kəsildi», «осталась без газа»)."""
    return "qeza" if _EMERGENCY.search(fold(title)) else "plan"


_REASONS = [
    (r"yeniden ?qur|modernl|yenilen|модерниз|реконструкц|замен", "yenidənqurma işləri", "модернизация сети"),
    (r"tikinti|строител", "tikinti işləri", "строительные работы"),
    (r"temir|ремонт", "təmir işləri", "ремонтные работы"),
    (r"qeza|авари", "qəza", "авария"),
    (r"profilakt|planli|планов|техническ\w* обслуж|texniki xidmet", "planlı işlər", "плановые работы"),
]


def find_reason(text: str) -> tuple[str, str]:
    t = fold(text)
    for rx, az, ru in _REASONS:
        if re.search(rx, t):
            return az, ru
    return "", ""


_UPPER = "A-ZƏÖÜĞIİŞÇА-ЯЁ"
_NAME = rf"(?:[{_UPPER}0-9][\w'’.-]*\.?\s?){{1,3}}?"
_KINDS_AZ = {"küçə": "küçəsi", "küç.": "küçəsi", "prospekt": "prospekti", "pr.": "prospekti", "döngə": "döngəsi",
             "dalan": "dalanı", "şosse": "şossesi", "massiv": "massivi", "bulvar": "bulvarı", "meydan": "meydanı"}
_STREET_AZ = re.compile(rf"({_NAME})\s*(küçə\w*|küç\.|prospekt\w*|pr\.|döngə\w*|dalan\w*|şosse\w*|massiv\w*|"
                        rf"bulvar\w*|meydan\w*)")
_PLURAL_AZ = re.compile(rf"((?:{_NAME}\s*,\s*)*{_NAME})\s+və\s+({_NAME})\s*(küçələr\w*|prospektlər\w*|döngələr\w*)")
_STREET_RU = re.compile(
    rf"(улиц[аеыу]|ул\.|проспект[аеу]?|пр-т|переул\w*|шоссе)\s+({_NAME})(?=[\s,.;)]|$)")
_PLURAL_RU = re.compile(rf"(улицах|улицы|проспектах)\s+((?:{_NAME}\s*,\s*)*{_NAME})\s+и\s+({_NAME})(?=[\s,.;)]|$)")


def _kind(word: str) -> str:
    return next((v for k, v in _KINDS_AZ.items() if word.startswith(k)), word)


def streets_by_rules(text: str) -> list[str]:
    """Улицы, названные в тексте явно («M.Rahim küçəsi», «P.Həşimov və Zeytun küçələri», «улица Ландау»)."""
    out = []

    def add(name: str) -> None:
        words = name.split()
        while words and places.find(words[-1]):      # «улица Набиева Ясамальского» без района
            words.pop()
        name = " ".join(words)
        if len(name) > 3 and name not in out:
            out.append(name)

    for m in _PLURAL_AZ.finditer(text):
        kind = _kind(m.group(3).replace("lər", ""))
        for name in re.split(r"\s*,\s*", m.group(1).strip()) + [m.group(2).strip()]:
            add(f"{name} {kind}")
    for m in _STREET_AZ.finditer(text):
        if not m.group(2).startswith(("küçələr", "prospektlər", "döngələr")):
            add(f"{m.group(1).strip()} {_kind(m.group(2))}")
    for m in _PLURAL_RU.finditer(text):
        for name in re.split(r"\s*,\s*", m.group(2).strip()) + [m.group(3).strip()]:
            add(f"улица {name}")
    for m in _STREET_RU.finditer(text):
        if not any(m.start() >= p.start() and m.start() < p.end() for p in _PLURAL_RU.finditer(text)):
            add(f"улица {m.group(2).strip()}" if m.group(1).startswith(("ул", "улиц")) else
                f"{m.group(1)} {m.group(2).strip()}")
    return out[:40]


# --- Разбор заметки ---------------------------------------------------------------------------------

@dataclass
class Segment:
    district: str
    settlement: str
    day: date
    day_end: date
    start: str
    end: str
    text: str
    disputed: bool = False
    streets: list[str] = field(default_factory=list)
    houses: str = ""
    reason_az: str = ""
    reason_ru: str = ""


@dataclass
class Note:
    services: list[str]
    kind: str
    agency: dict[str, str]
    day: date
    day_end: date
    disputed: bool
    segments: list[Segment]


_SENTENCE = re.compile(r"(?<=[.;!?])\s+(?=[{}0-9«\"])".format(_UPPER))


def _units(paragraphs: list[str]) -> list[str]:
    """Абзацы; абзац с несколькими районами и несколькими промежутками времени делится на предложения."""
    units = []
    for para in paragraphs:
        dist = {p.district for _, p in places.find(para)}
        if len(dist) > 1 and len(find_times(para)) > 1:
            units += [s for s in _SENTENCE.split(para) if s.strip()]
        else:
            units.append(para)
    return units


def parse_note(title: str, text: str, published: datetime) -> Note | None:
    """Разбор заметки. None, если это не объявление об отключении в Баку."""
    services = services_in_title(title)
    if not services:
        return None
    pub = published.astimezone(TZ).date()
    paragraphs = [p.strip() for p in (text or "").split("\n") if p.strip()]
    full = "\n".join([title] + paragraphs)
    head = "\n".join([title] + paragraphs[:2])
    title_places = places.find(title)
    if places.mentions_region(title) and not title_places and not places.mentions_baku(title):
        return None                       # в заголовке другой район или страна: «Cəlilabadda qaz olmayacaq»
    if not places.find(full):
        if not places.mentions_baku(head) or places.mentions_region(head):
            return None                   # ни места в Баку, ни слова «Bakı» в начале: заметка о регионах

    rel = relative_day(title, pub) or relative_day(" ".join(paragraphs[:1]), pub)
    title_dates = find_dates(title, pub)
    units = _units(paragraphs) or [title]
    unit_places = [places.find(u) for u in units]
    note_dates = list(title_dates)
    for u, found in zip(units, unit_places):
        if not found:
            note_dates += [d for d in find_dates(u, pub) if d not in note_dates]
    if not note_dates:
        # В абзацах с местами тоже бывают даты: берём первую как общую.
        for u in units:
            note_dates += [d for d in find_dates(u, pub) if d not in note_dates]
            if note_dates:
                break
    main = title_dates[0] if title_dates else (note_dates[0] if note_dates else None)
    disputed = False
    if main is None:
        main = (rel, rel) if rel else (pub, pub)
    else:
        lo, hi = min(d[0] for d in note_dates), max(d[1] for d in note_dates)
        if not title_dates and (hi - lo).days <= 3:
            main = (lo, hi)               # «dekabrın 9-u saat 10:00-dan 10-u saat 18:00-dək»: работы на два дня
        ranges = {d for d in note_dates if not (main[0] <= d[0] and d[1] <= main[1])}
        disputed = bool(ranges) or bool(rel and not (main[0] <= rel <= main[1]))

    note_times = []
    for u, found in zip(units, unit_places):
        if not found:
            note_times = find_times(u)
            if note_times:
                break

    segments: list[Segment] = []
    for u, found in zip(units, unit_places):
        times = find_times(u)
        if not found:
            # Абзац без места, но с часами, относится к предыдущему участку.
            if times and segments and not segments[-1].start:
                segments[-1].start, segments[-1].end = times[0]
                segments[-1].text += "\n" + u
            elif segments and len(segments[-1].text) < EXCERPT and streets_by_rules(u):
                segments[-1].text += "\n" + u
            continue
        own = find_dates(u, pub)
        day, day_end = own[0] if own else main
        seg_disputed = disputed or bool(own and rel and not (own[0][0] <= rel <= own[0][1]))
        start, end = (times or note_times or [("", "")])[0]
        for district, settlement, chunk in _place_chunks(u, found):
            known = next((s for s in segments if (s.district, s.settlement) == (district, settlement)
                          and s.day == day), None)
            if known:
                known.text += "\n" + chunk
                continue
            segments.append(Segment(district, settlement, day, day_end, start, end, chunk, seg_disputed))
    if not segments:
        found = places.find(title)
        pairs = _place_pairs(found) if found else [("", "")]
        start, end = (note_times or [("", "")])[0]
        body = "\n".join(paragraphs) or title
        segments = [Segment(d, s, main[0], main[1], start, end, body, disputed) for d, s in pairs]
    agency = {s: find_agency(full, s) for s in services}
    for seg in segments:
        seg.text = seg.text[:EXCERPT * 3]
        seg.streets = streets_by_rules(seg.text)
        seg.reason_az, seg.reason_ru = find_reason(seg.text)
        if not seg.reason_az and len(segments) == 1:
            seg.reason_az, seg.reason_ru = find_reason(full)
    return Note(services, find_kind(title), agency, main[0], main[1], disputed, _merge_district_only(segments))


def _merge_district_only(segments: list[Segment]) -> list[Segment]:
    """«Səbail rayonunun Badamdar qəsəbəsində ...»: участок «весь Səbail» без своих улиц сливается с посёлком."""
    out = []
    for seg in segments:
        if not seg.settlement and not seg.streets and any(
                o.district == seg.district and o.settlement and o.day == seg.day for o in segments):
            target = next(o for o in segments if o.district == seg.district and o.settlement and o.day == seg.day)
            if not target.start and seg.start:
                target.start, target.end = seg.start, seg.end
            if not target.reason_az and seg.reason_az:
                target.reason_az, target.reason_ru = seg.reason_az, seg.reason_ru
            continue
        out.append(seg)
    return out


def _place_pairs(found: list[tuple[int, places.Place]]) -> list[tuple[str, str]]:
    return list(dict.fromkeys((d, s) for d, s, _ in _place_chunks("", found)))


def _place_chunks(text: str, found: list[tuple[int, places.Place]]) -> list[tuple[str, str, str]]:
    """(район, посёлок, кусок текста) для мест абзаца.

    Посёлок задаёт свой район; район, сразу за которым назван посёлок («Pirallahı RETSİ-nin Zirə
    qəsəbəsində»), отдельным участком не считается. Если в абзаце несколько мест, текст режется
    по ним, чтобы улицы одного района не попали в другой; начало абзаца (дата, часы) остаётся у первого.
    """
    keep = []
    for i, (pos, p) in enumerate(found):
        nxt = found[i + 1] if i + 1 < len(found) else None
        if p.kind == "district" and nxt and nxt[1].kind == "settlement" and nxt[0] - pos < 45:
            continue
        keep.append((pos, p))
    out: list[tuple[str, str, str]] = []
    for i, (pos, p) in enumerate(keep):
        begin = 0 if i == 0 else pos
        end = keep[i + 1][0] if i + 1 < len(keep) else len(text)
        if i + 1 < len(keep):
            # Район, к которому относится следующий посёлок, начинается раньше посёлка.
            prev = [q for q, pl in found if keep[i][0] < q < end]
            end = min(prev) if prev else end
        chunk = text[begin:end] if len(keep) > 1 else text
        pair = (p.district, p.slug) if p.kind == "settlement" else (p.slug, "")
        hit = next((j for j, o in enumerate(out) if o[:2] == pair), None)
        if hit is None:
            out.append((*pair, chunk))
        else:
            out[hit] = (*pair, out[hit][2] + " " + chunk)
    return out


# --- Улицы через Claude ------------------------------------------------------------------------------

SYSTEM = (
    "You extract data from Azerbaijani or Russian news notes about planned power, gas or water outages in "
    "Baku. The note is split into numbered parts. For each part return: streets — the streets, avenues, "
    "lanes, residential complexes and named areas where supply will be cut, written exactly as in the text "
    "(keep abbreviations like «M.Rahim», do not translate, do not add «küçəsi» if it is not there); houses — "
    "house or building numbers if listed, as one short string copied from the text, else empty; reason_az "
    "and reason_ru — the reason in 2-5 words in Azerbaijani and in Russian (e.g. «təmir işləri» / «ремонтные "
    "работы»), else empty. Use only what is written in the part. Do not include districts, settlements, "
    "substations or the agency as streets."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "parts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer"},
                    "streets": {"type": "array", "items": {"type": "string"}},
                    "houses": {"type": "string"},
                    "reason_az": {"type": "string"},
                    "reason_ru": {"type": "string"},
                },
                "required": ["n", "streets", "houses", "reason_az", "reason_ru"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["parts"],
    "additionalProperties": False,
}


def ai_enabled() -> bool:
    return bool(config.OUTAGES_AI and config.ANTHROPIC_API_KEY)


def _in_text(street: str, text: str) -> bool:
    """Все значимые слова названия улицы есть в тексте (сокращения вроде «M.» пропускаются)."""
    words = [w for w in re.findall(r"\w+", fold(street)) if len(w) >= 3]
    folded = fold(text)
    return bool(words) and all(w[:max(3, len(w) - 3)] in folded for w in words)


def enrich_with_ai(client, title: str, note: Note) -> bool:
    """Улицы, дома и причина для каждого участка от Claude. Ошибки API пробрасываются наверх."""
    parts = "\n\n".join(f"[{i + 1}]\n{seg.text}" for i, seg in enumerate(note.segments))
    response = client.messages.create(
        model=config.OUTAGES_MODEL,
        max_tokens=4000,
        system=SYSTEM,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": f"Title: {title}\n\n{parts}"}],
    )
    if response.stop_reason != "end_turn":
        log.warning("отключения: разбор улиц не получен, stop_reason=%s", response.stop_reason)
        return False
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except ValueError:
        return False
    for part in data.get("parts") or []:
        n = part.get("n")
        if not isinstance(n, int) or not 1 <= n <= len(note.segments):
            continue
        seg = note.segments[n - 1]
        streets = [s.strip() for s in part.get("streets") or [] if isinstance(s, str) and s.strip()]
        streets = [s for s in streets if _in_text(s, seg.text)][:40]
        if streets:
            seg.streets = list(dict.fromkeys(streets))
        houses = (part.get("houses") or "").strip()
        if houses and re.search(r"\d", houses) and all(n in fold(seg.text) for n in re.findall(r"\d+", houses)):
            seg.houses = houses[:300]
        if part.get("reason_az") and part.get("reason_ru"):
            seg.reason_az, seg.reason_ru = part["reason_az"].strip()[:80], part["reason_ru"].strip()[:80]
    return True


# --- Таблица и склейка дублей ------------------------------------------------------------------------

def _street_keys(streets: list[str]) -> set[str]:
    keys = set()
    for s in streets:
        words = [w for w in re.findall(r"\w+", fold(s)) if len(w) >= 4 and not w.startswith(
            ("kuce", "prosp", "dong", "dalan", "sosse", "massiv", "улиц", "просп", "переул", "шосс"))]
        if words:
            keys.add(max(words, key=len)[:7])    # фамилия: «M.Rahim küçəsi» и «Mehdi Rahim küçəsi» дают rahim
    return keys


def _same(row, service: str, seg: Segment) -> bool:
    if row["service"] != service or row["district"] != seg.district:
        return False
    if not (row["day"] <= seg.day_end.isoformat() and seg.day.isoformat() <= row["day_end"]):
        return False
    if row["settlement"] and seg.settlement:
        return row["settlement"] == seg.settlement
    a, b = _street_keys(json.loads(row["streets"])), _street_keys(seg.streets)
    # Одна заметка пишет «в Səbail», другая уточняет «в посёлке Badamdar»: это одно объявление.
    if (not row["settlement"] and not a) or (not seg.settlement and not b):
        return True
    if a and b:
        return len(a & b) / min(len(a), len(b)) >= 0.5
    return not a and not b and row["settlement"] == seg.settlement


def _slug(conn, service: str, seg: Segment, matched: list[dict]) -> str:
    where = seg.settlement or seg.district or "baki"
    known = next((m["slug"] for m in matched if m.get("slug")), "")
    first = known[:40] if known else (slugify(fold(seg.streets[0]), 40) if seg.streets else "")
    base = "-".join(p for p in (seg.day.isoformat(), where, first) if p)
    slug, n = base, 2
    while conn.execute("SELECT 1 FROM outages WHERE service = ? AND slug = ?", (service, slug)).fetchone():
        slug, n = f"{base}-{n}", n + 1
    return slug


_GENERIC = re.compile(r"^(qesebe\w*|erazi\w*|bezi|rayon\w*|retsi\w*|посел\w*|пос|территор\w*|район\w*|некотор\w*|в|на)$")


def _only_place(street: str, district: str | None, settlement: str | None) -> bool:
    """«Badamdar qəsəbəsi» в записи о самом Badamdar: это посёлок участка, а не улица."""
    own = [p for p in (places.settlements().get(settlement or ""), places.districts().get(district or "")) if p]
    known = {w for p in own for n in (p.az, p.ru) for w in re.findall(r"\w+", fold(n)) if len(w) >= 3}
    words = [w for w in re.findall(r"\w+", fold(street)) if not _GENERIC.match(w)]
    return bool(known) and all(any(w.startswith(k) for k in known) for w in words)


def store(conn, article, note: Note, now: datetime) -> list[int]:
    """Записывает участки заметки в outages, склеивая с уже известными. Возвращает id записей."""
    ids = []
    for service in note.services:
        for seg in note.segments:
            seg.streets = [st for st in seg.streets if not _only_place(st, seg.district, seg.settlement)]
            seg.district, matched = street_index.resolve(conn, seg.district, seg.streets)
            candidates = conn.execute(
                "SELECT * FROM outages WHERE service = ? AND district = ? AND day <= ? AND day_end >= ?",
                (service, seg.district, seg.day_end.isoformat(), seg.day.isoformat())).fetchall()
            row = next((r for r in candidates if _same(r, service, seg)), None)
            if row is None:
                cur = conn.execute(
                    "INSERT INTO outages(service, kind, day, day_end, time_from, time_to, district, settlement, streets, "
                    "streets_matched, houses, reason_az, reason_ru, agency, disputed, note, slug, created_at, updated_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (service, note.kind, seg.day.isoformat(), seg.day_end.isoformat(), seg.start, seg.end,
                     seg.district, seg.settlement, json.dumps(seg.streets, ensure_ascii=False),
                     json.dumps(matched, ensure_ascii=False), seg.houses,
                     seg.reason_az, seg.reason_ru, note.agency.get(service, ""), int(seg.disputed),
                     seg.text[:EXCERPT], _slug(conn, service, seg, matched), _iso(now), _iso(now)))
                oid = cur.lastrowid
            else:
                oid = row["id"]
                old_streets = json.loads(row["streets"])
                streets = old_streets + [s for s in seg.streets if s not in old_streets
                                         and not _street_keys([s]) <= _street_keys(old_streets)]
                conflict = bool(seg.start and row["time_from"] and seg.start != row["time_from"]) or (
                    row["day"] != seg.day.isoformat())
                _, all_matched = street_index.resolve(conn, seg.district, streets[:60])
                conn.execute(
                    "UPDATE outages SET settlement = CASE WHEN settlement = '' THEN ? ELSE settlement END, "
                    "streets_matched = ?, streets = ?, time_from = CASE WHEN time_from = '' THEN ? ELSE time_from END, "
                    "time_to = CASE WHEN time_to = '' THEN ? ELSE time_to END, houses = CASE WHEN houses = '' THEN ? ELSE houses END, "
                    "reason_az = CASE WHEN reason_az = '' THEN ? ELSE reason_az END, "
                    "reason_ru = CASE WHEN reason_ru = '' THEN ? ELSE reason_ru END, "
                    "agency = CASE WHEN agency = '' THEN ? ELSE agency END, "
                    "disputed = MAX(disputed, ?), updated_at = ? WHERE id = ?",
                    (seg.settlement, json.dumps(all_matched, ensure_ascii=False), json.dumps(streets[:60], ensure_ascii=False), seg.start, seg.end, seg.houses, seg.reason_az,
                     seg.reason_ru, note.agency.get(service, ""), int(seg.disputed or conflict), _iso(now), oid))
            conn.execute(
                "INSERT OR IGNORE INTO outage_sources(outage_id, article_id, url, source, lang, published_at) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (oid, article["id"], article["url"], article["source"], article["lang"], article["published_at"]))
            if oid not in ids:
                ids.append(oid)
    return ids


# --- Шаг сборщика ------------------------------------------------------------------------------------

def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def candidates(conn, now: datetime, days: int, only_new: bool = True) -> list:
    """Свежие заметки, чьи заголовки похожи на объявление об отключении."""
    rows = conn.execute(
        "SELECT a.id, a.url, a.title, a.summary, a.body, a.body_status, a.published_at, a.fetched_at, "
        "COALESCE(NULLIF(s.title, ''), s.name) AS source, s.lang AS lang FROM articles a "
        "JOIN sources s ON s.id = a.source_id WHERE a.published_at >= ? "
        + ("AND a.id NOT IN (SELECT article_id FROM outage_checked) " if only_new else "")
        + "ORDER BY a.published_at", (_iso(now - timedelta(days=days)),)).fetchall()
    return [r for r in rows if services_in_title(r["title"])]


def _ai_used_today(conn, now: datetime) -> int:
    return conn.execute("SELECT COUNT(*) FROM outage_checked WHERE ai = 1 AND checked_at >= ?",
                        (_iso(now - timedelta(hours=24)),)).fetchone()[0]


def process(conn, row, now: datetime, client=None, save: bool = True) -> tuple[str, Note | None]:
    """Разбирает одну заметку. Возвращает (итог, разбор)."""
    text = row["body"] or row["summary"] or ""
    note = parse_note(row["title"], text, _parse_iso(row["published_at"]))
    if note is None:
        result, ai = "not-baku", 0
    else:
        ai = 0
        if client is not None:
            try:
                ai = int(enrich_with_ai(client, row["title"], note))
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
                log.warning("отключения: ключ ANTHROPIC_API_KEY не принят, улицы разобраны правилами")
            except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.APIStatusError) as exc:
                log.warning("отключения: Claude API недоступен (%s), улицы разобраны правилами", type(exc).__name__)
        result = "outage"
        if save:
            ids = store(conn, row, note, now)
            result = "outage:" + ",".join(map(str, ids))
    if save:
        conn.execute("INSERT OR REPLACE INTO outage_checked(article_id, result, checked_at, ai) VALUES(?, ?, ?, ?)",
                     (row["id"], result, _iso(now), ai))
    return result, note


def run(conn, now: datetime, client=None) -> dict:
    """Шаг сборщика: разбирает новые заметки об отключениях."""
    stats = {"outages_new_notes": 0}
    if not config.OUTAGES_ON:
        return stats
    rows = candidates(conn, now, LOOKBACK_DAYS)
    for row in rows:
        waiting = not row["body"] and row["body_status"] == "" and \
            _parse_iso(row["fetched_at"]) > now - timedelta(minutes=BODY_WAIT_MINUTES)
        if waiting:
            continue                      # полный текст ещё не скачан: в нём улицы и часы
        use_ai = ai_enabled() and _ai_used_today(conn, now) < config.OUTAGES_AI_DAILY_LIMIT
        if use_ai and client is None:
            client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, max_retries=2, timeout=60)
        process(conn, row, now, client if use_ai else None)
        stats["outages_new_notes"] += 1
        conn.commit()
    # Заметки, не похожие на отключения, отмечать не нужно: candidates смотрит только на заголовки.
    return stats


# --- Команда для сервера -----------------------------------------------------------------------------

def _print_note(row, result: str, note: Note | None) -> None:
    print(f"\n{row['published_at'][:16]} {row['source']}: {row['title']}\n  {row['url']}")
    if note is None:
        print(f"  -> пропущено ({result})")
        return
    flag = "  СПОРНАЯ ДАТА" if note.disputed else ""
    print(f"  -> {'+'.join(note.services)}, {note.kind}, ведомство: {', '.join(v for v in note.agency.values() if v) or '?'}"
          f", дата {note.day}{'..' + str(note.day_end) if note.day_end != note.day else ''}{flag}")
    for seg in note.segments:
        where = "/".join(p for p in (seg.district or "район?", seg.settlement) if p)
        hours = f"{seg.start or '?'}–{seg.end or '?'}"
        print(f"     {where} {seg.day} {hours}{' спорная' if seg.disputed else ''}; причина: {seg.reason_ru or '-'}")
        if seg.streets:
            print(f"       улицы: {'; '.join(seg.streets)}")
        if seg.houses:
            print(f"       дома: {seg.houses}")


def main() -> None:
    from . import db
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    args = sys.argv[1:]
    conn = db.connect()
    now = datetime.now(timezone.utc)

    def number(flag: str, default: int) -> int:
        i = args.index(flag)
        return int(args[i + 1]) if i + 1 < len(args) and args[i + 1].isdigit() else default

    client = None
    if "--ai" in args or "--rebuild" in args:
        if ai_enabled():
            client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, max_retries=2, timeout=60)
        elif "--ai" in args:
            print("ANTHROPIC_API_KEY не задан или GAPP_OUTAGES_AI=0: улицы разбираются правилами.")
    if "--scan" in args:
        days = number("--scan", 7)
        rows = candidates(conn, now, days, only_new=False)
        print(f"Заметок с похожим заголовком за {days} дн.: {len(rows)}")
        for row in rows:
            result, note = process(conn, row, now, client, save=False)
            _print_note(row, result, note)
        return
    if "--rebuild" in args:
        days = number("--rebuild", 14)
        conn.executescript("DELETE FROM outage_sources; DELETE FROM outages; DELETE FROM outage_checked;")
        rows = candidates(conn, now, days)
        for row in rows:
            process(conn, row, now, client)
        conn.commit()
        print(f"Разобрано заметок: {len(rows)}")
    today = now.astimezone(TZ).date().isoformat()
    rows = conn.execute(
        "SELECT o.*, (SELECT COUNT(*) FROM outage_sources WHERE outage_id = o.id) AS n FROM outages o "
        "WHERE day_end >= ? AND hidden = 0 ORDER BY day, service, district", (today,)).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM outages").fetchone()[0]
    print(f"Записей всего: {total}; сегодня и позже: {len(rows)}. Разбор улиц Claude: "
          f"{'включён' if ai_enabled() else 'выключен'}.")
    for r in rows:
        streets = "; ".join(json.loads(r["streets"])[:6])
        print(f"{r['day']} {r['time_from'] or '?'}–{r['time_to'] or '?'} {r['service']:4} {r['district'] or '?'}"
              f"{'/' + r['settlement'] if r['settlement'] else ''} [{r['n']} ист.]{' СПОРНАЯ' if r['disputed'] else ''}"
              f" {streets}")


if __name__ == "__main__":
    main()
