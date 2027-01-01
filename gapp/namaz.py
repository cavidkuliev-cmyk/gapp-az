"""Время намаза по городам Азербайджана: астрономический расчёт, без внешних источников.

Метод Джафари, как в календарях для Азербайджана: сюбх при Солнце на 16° под горизонтом,
магриб при 4°, иша при 14°, аср по длине тени, равной предмету, полночь посередине между
заходом Солнца и утренним сюбхом. Восход и заход по верхнему краю диска (0.833°).
Сверено с таблицей Баку на декабрь 2026 года (islam.az, метод Джафари): совпадает до минуты.

Адреса: ru /namaz (Баку) и /namaz/{город}; az /az/namaz-vaxti и /az/namaz-vaxti/{şəhər}.
"""
import math
from datetime import date, datetime, timedelta, timezone

TZ = timezone(timedelta(hours=4))          # Азербайджан: UTC+4 круглый год
FAJR, MAGHRIB, ISHA, HORIZON = 16.0, 4.0, 14.0, 0.833
DAYS = 30                                  # сколько дней в таблице на странице города

PRAYERS = ("fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha", "midnight")
NAMES = {
    "ru": {"fajr": "Субх", "sunrise": "Восход", "dhuhr": "Зухр", "asr": "Аср", "maghrib": "Магриб",
           "isha": "Иша", "midnight": "Полночь"},
    "az": {"fajr": "Sübh", "sunrise": "Günəş", "dhuhr": "Zöhr", "asr": "Əsr", "maghrib": "Məğrib",
           "isha": "İşa", "midnight": "Gecə yarısı"},
}

# slug, az, ru, ru в предложном падеже («в Баку»), широта, долгота.
CITIES = [
    ("baki", "Bakı", "Баку", "Баку", 40.37, 49.83),
    ("gence", "Gəncə", "Гянджа", "Гяндже", 40.6828, 46.3606),
    ("sumqayit", "Sumqayıt", "Сумгайыт", "Сумгайыте", 40.5897, 49.6686),
    ("mingecevir", "Mingəçevir", "Мингячевир", "Мингячевире", 40.7703, 47.0496),
    ("naxcivan", "Naxçıvan", "Нахчыван", "Нахчыване", 39.2089, 45.4122),
    ("lenkeran", "Lənkəran", "Ленкорань", "Ленкорани", 38.7529, 48.8475),
    ("seki", "Şəki", "Шеки", "Шеки", 41.1919, 47.1706),
    ("quba", "Quba", "Губа", "Губе", 41.3611, 48.5126),
    ("qusar", "Qusar", "Гусар", "Гусаре", 41.4275, 48.4303),
    ("xacmaz", "Xaçmaz", "Хачмаз", "Хачмазе", 41.4635, 48.8060),
    ("samaxi", "Şamaxı", "Шамахы", "Шамахы", 40.6303, 48.6414),
    ("qebele", "Qəbələ", "Габала", "Габале", 40.9814, 47.8458),
    ("zaqatala", "Zaqatala", "Загатала", "Загатале", 41.6316, 46.6433),
    ("semkir", "Şəmkir", "Шамкир", "Шамкире", 40.8298, 46.0189),
    ("qazax", "Qazax", "Газах", "Газахе", 41.0933, 45.3661),
    ("yevlax", "Yevlax", "Евлах", "Евлахе", 40.6172, 47.1500),
    ("berde", "Bərdə", "Барда", "Барде", 40.3744, 47.1266),
    ("sirvan", "Şirvan", "Ширван", "Ширване", 39.9317, 48.9206),
    ("sabirabad", "Sabirabad", "Сабирабад", "Сабирабаде", 40.0128, 48.4789),
    ("salyan", "Salyan", "Сальян", "Сальяне", 39.5961, 48.9847),
    ("masalli", "Masallı", "Масаллы", "Масаллы", 39.0342, 48.6656),
    ("astara", "Astara", "Астара", "Астаре", 38.4561, 48.8750),
    ("susa", "Şuşa", "Шуша", "Шуше", 39.7583, 46.7489),
    ("xankendi", "Xankəndi", "Ханкенди", "Ханкенди", 39.8153, 46.7519),
]
BY_SLUG = {c[0]: c for c in CITIES}
DEFAULT = "baki"

T = {
    "ru": {
        "base": "/namaz", "section": "Время намаза",
        "h1": "Время намаза в {city} сегодня, {date}",
        "title": "Время намаза в {city} сегодня, {date}: субх, зухр, аср, магриб, иша | Gapp.az",
        "desc": "Время намаза в {city} на {date}: субх {fajr}, восход {sunrise}, зухр {dhuhr}, аср {asr}, "
                "магриб {maghrib}, иша {isha}. Календарь на 30 дней.",
        "next": "Следующий намаз", "at": "в", "table": "Календарь на 30 дней", "date": "Дата",
        "cities": "Другие города", "today": "сегодня",
        "note": "Время рассчитано астрономически по координатам города (метод Джафари: субх 16°, магриб 4°, "
                "иша 14°). От календаря Управления мусульман Кавказа и времени азана в мечети оно может "
                "отличаться на 1–2 минуты.",
    },
    "az": {
        "base": "/az/namaz-vaxti", "section": "Namaz vaxtı",
        "h1": "{city} namaz vaxtı bu gün, {date}",
        "title": "{city} namaz vaxtı bu gün, {date}: sübh, zöhr, əsr, məğrib, işa | Gapp.az",
        "desc": "{city} üçün {date} namaz vaxtları: sübh {fajr}, günəş {sunrise}, zöhr {dhuhr}, əsr {asr}, "
                "məğrib {maghrib}, işa {isha}. 30 günlük təqvim.",
        "next": "Növbəti namaz", "at": "saat", "table": "30 günlük təqvim", "date": "Tarix",
        "cities": "Digər şəhərlər", "today": "bu gün",
        "note": "Vaxtlar şəhərin koordinatlarına görə astronomik hesablanıb (Cəfəri metodu: sübh 16°, məğrib 4°, "
                "işa 14°). Qafqaz Müsəlmanları İdarəsinin təqvimindən və məsciddə azan vaxtından 1–2 dəqiqə "
                "fərqlənə bilər.",
    },
}


# --- Астрономия (формулы из «Astronomical Algorithms» Ж. Мееуса в упрощённом виде US Naval Observatory) ---

def _sin(d): return math.sin(math.radians(d))
def _cos(d): return math.cos(math.radians(d))
def _tan(d): return math.tan(math.radians(d))


def _julian(day: date) -> float:
    y, m = day.year, day.month
    if m <= 2:
        y, m = y - 1, m + 12
    a = y // 100
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + day.day + 2 - a + a // 4 - 1524.5


def _sun(jd: float) -> tuple[float, float]:
    """Склонение Солнца (градусы) и уравнение времени (часы)."""
    d = jd - 2451545.0
    g = (357.529 + 0.98560028 * d) % 360
    q = (280.459 + 0.98564736 * d) % 360
    lon = (q + 1.915 * _sin(g) + 0.020 * _sin(2 * g)) % 360
    e = 23.439 - 0.00000036 * d
    ra = math.degrees(math.atan2(_cos(e) * _sin(lon), _cos(lon))) / 15 % 24
    decl = math.degrees(math.asin(_sin(e) * _sin(lon)))
    return decl, (q / 15 - ra + 12) % 24 - 12


def times(day: date, lat: float, lon: float) -> dict[str, datetime]:
    """Время каждого намаза (и заход Солнца, sunset) в этот день по бакинскому времени."""
    jd = _julian(day) - lon / 360

    def noon(t):
        return 12 - _sun(jd + t / 24)[1]

    def at_angle(angle, t, after):
        decl = _sun(jd + t / 24)[0]
        c = (-_sin(angle) - _sin(decl) * _sin(lat)) / (_cos(decl) * _cos(lat))
        h = math.degrees(math.acos(max(-1.0, min(1.0, c)))) / 15
        return noon(t) + (h if after else -h)

    def asr(t):
        decl = _sun(jd + t / 24)[0]
        return -math.degrees(math.atan(1 / (1 + _tan(abs(lat - decl)))))

    # Два прохода: сначала по примерному времени, затем по уточнённому.
    raw = {"fajr": 5, "sunrise": 6, "dhuhr": 12, "asr": 13, "sunset": 18, "maghrib": 18, "isha": 18}
    for _ in range(2):
        raw = {"fajr": at_angle(FAJR, raw["fajr"], False), "sunrise": at_angle(HORIZON, raw["sunrise"], False),
               "dhuhr": noon(raw["dhuhr"]), "asr": at_angle(asr(raw["asr"]), raw["asr"], True),
               "sunset": at_angle(HORIZON, raw["sunset"], True), "maghrib": at_angle(MAGHRIB, raw["maghrib"], True),
               "isha": at_angle(ISHA, raw["isha"], True)}
    raw["midnight"] = raw["sunset"] + (raw["fajr"] + 24 - raw["sunset"]) / 2
    start = datetime(day.year, day.month, day.day, tzinfo=TZ)
    shift = 4 - lon / 15
    result = {}
    for key in (*PRAYERS, "sunset"):         # заход Солнца — для ифтара у суннитов (gapp/ramazan.py)
        minutes = math.floor((raw[key] + shift) * 60 + 0.5)
        result[key] = start + timedelta(minutes=minutes)
    return result


# --- Для страниц ---

def today(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(TZ).date()


def city_name(slug: str, lang: str, case: str = "") -> str:
    c = BY_SLUG[slug]
    return c[1] if lang == "az" else (c[3] if case == "in" else c[2])


def path(slug: str, lang: str) -> str:
    return T[lang]["base"] if slug == DEFAULT else f"{T[lang]['base']}/{slug}"


def date_label(day: date, months: list[str]) -> str:
    return f"{day.day} {months[day.month - 1]}"


def hhmm(moment: datetime) -> str:
    return moment.strftime("%H:%M")


def city_times(slug: str, day: date) -> dict[str, datetime]:
    _, _, _, _, lat, lon = BY_SLUG[slug]
    return times(day, lat, lon)


def next_prayer(slug: str, now: datetime) -> tuple[str, datetime]:
    """Ближайший из пяти намазов после этого момента (после иши — субх следующего дня)."""
    day = today(now)
    for d in (day, day + timedelta(days=1)):
        t = city_times(slug, d)
        for key in ("fajr", "dhuhr", "asr", "maghrib", "isha"):
            if t[key] > now:
                return key, t[key]
    raise AssertionError("unreachable")
