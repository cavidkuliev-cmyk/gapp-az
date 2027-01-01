"""Праздники и нерабочие дни Азербайджана (bayram və qeyri-iş günləri) по годам.

Источники на 2027 год:
- статья 105 Трудового кодекса: список праздников; если праздник совпал с субботой или воскресеньем,
  выходной переносится на следующий рабочий день (п. 5);
- решение Кабинета министров № 418 от 16 декабря 2026 года: Рамазан байрамы 9–10 марта,
  Новруз 20–24 марта, Гурбан байрамы 16–17 мая;
- производственный календарь 2027 Министерства труда и соцзащиты (sosial.gov.az): перенесённые
  выходные 4 января, 25–26 марта, 10 мая, 18 мая, 28 июня (при шестидневке — 25 марта, 10 и 18 мая);
  241 рабочий день и 1922 часа при 40-часовой пятидневке.

Чтобы выпустить следующий год, добавьте его в YEARS (и проверьте тест на число рабочих дней).
Адреса: ru /prazdniki, az /az/bayram-gunleri.
"""
from datetime import date, timedelta

# (первый день, последний день, ключ названия). Дни траура — отдельно: нерабочие, но не праздник.
YEARS = {
    2027: {
        "holidays": [
            (date(2027, 1, 1), date(2027, 1, 2), "new_year"),
            (date(2027, 1, 20), date(2027, 1, 20), "mourning"),
            (date(2027, 3, 8), date(2027, 3, 8), "women"),
            (date(2027, 3, 9), date(2027, 3, 10), "ramazan"),
            (date(2027, 3, 20), date(2027, 3, 24), "novruz"),
            (date(2027, 5, 9), date(2027, 5, 9), "victory_fascism"),
            (date(2027, 5, 16), date(2027, 5, 17), "qurban"),
            (date(2027, 5, 28), date(2027, 5, 28), "independence"),
            (date(2027, 6, 15), date(2027, 6, 15), "salvation"),
            (date(2027, 6, 26), date(2027, 6, 26), "army"),
            (date(2027, 11, 8), date(2027, 11, 8), "victory"),
            (date(2027, 11, 9), date(2027, 11, 9), "flag"),
            (date(2027, 12, 31), date(2027, 12, 31), "solidarity"),
        ],
        # перенесённый выходной → праздник, из-за которого он перенесён (5-дневная неделя)
        "transfers": {
            date(2027, 1, 4): "new_year", date(2027, 3, 25): "novruz", date(2027, 3, 26): "novruz",
            date(2027, 5, 10): "victory_fascism", date(2027, 5, 18): "qurban", date(2027, 6, 28): "army",
        },
        "work_days": 241, "work_hours": 1922,
    },
}
YEAR = max(YEARS)
RELIGIOUS = {"ramazan", "qurban"}          # даты по решению Кабмина, остальные фиксированы в кодексе

NAMES = {
    "ru": {
        "new_year": "Новый год", "mourning": "День всенародной скорби", "women": "Международный женский день",
        "ramazan": "Рамазан байрамы (Ураза-байрам)", "novruz": "Новруз байрамы",
        "victory_fascism": "День победы над фашизмом", "qurban": "Гурбан байрамы (Курбан-байрам)",
        "independence": "День независимости", "salvation": "День национального спасения",
        "army": "День Вооружённых сил", "victory": "День Победы", "flag": "День Государственного флага",
        "solidarity": "День солидарности азербайджанцев мира",
    },
    "az": {
        "new_year": "Yeni il bayramı", "mourning": "Ümumxalq Hüzn Günü", "women": "Qadınlar günü",
        "ramazan": "Ramazan bayramı", "novruz": "Novruz bayramı",
        "victory_fascism": "Faşizm üzərində qələbə günü", "qurban": "Qurban bayramı",
        "independence": "Müstəqillik Günü", "salvation": "Azərbaycan xalqının Milli Qurtuluş Günü",
        "army": "Azərbaycan Respublikasının Silahlı Qüvvələri Günü", "victory": "Zəfər Günü",
        "flag": "Azərbaycan Respublikasının Dövlət Bayrağı Günü",
        "solidarity": "Dünya azərbaycanlılarının həmrəyliyi günü",
    },
}

WEEKDAYS = {
    "ru": ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"],
    "az": ["bazar ertəsi", "çərşənbə axşamı", "çərşənbə", "cümə axşamı", "cümə", "şənbə", "bazar"],
}

T = {
    "ru": {
        "base": "/prazdniki", "section": "Праздники {year}",
        "h1": "Праздники и выходные дни в Азербайджане в {year} году",
        "title": "Праздники и выходные {year} в Азербайджане: нерабочие дни, переносы, Новруз | Gapp.az",
        "desc": "Календарь праздников и нерабочих дней Азербайджана на {year} год: Новруз {novruz}, "
                "Рамазан байрамы {ramazan}, Гурбан байрамы {qurban}, переносы выходных и длинные выходные.",
        "next": "Ближайший праздник — {name}, {date} (через {days}).",
        "today": "Сегодня нерабочий день: {name}.",
        "over": "Праздники {year} года закончились.",
        "table": "Праздничные и нерабочие дни {year}", "date": "Дата", "weekday": "День недели",
        "holiday": "Праздник", "rest": "Отдыхаем", "days_off": "дн. подряд",
        "transfer": "Перенесённый выходной", "transfer_for": "перенос за {name}",
        "mourning_note": "нерабочий день, не праздник",
        "long": "Длинные выходные {year}", "long_row": "{span}: {n} подряд",
        "stats": "Рабочее время {year}",
        "stats_text": "При пятидневной 40-часовой неделе в {year} году {work} рабочий день, норма — {hours} часа. "
                      "В предпраздничные дни рабочий день короче на один час.",
        "ramazan_link": "Календарь Рамазана {year}: имсак и ифтар по дням",
        "namaz_link": "Время намаза на каждый день",
        "note": "Новый год, Новруз и другие светские праздники закреплены в статье 105 Трудового кодекса. "
                "Даты Рамазан и Гурбан байрамы каждый год утверждает Кабинет министров: на {year} год — "
                "решение № 418 от 16 декабря 2026 года. Если праздник выпадает на субботу или воскресенье, "
                "выходной переносится на следующий рабочий день. Переносы и число рабочих дней — по "
                "производственному календарю Министерства труда и социальной защиты населения. "
                "При шестидневной рабочей неделе переносы другие: 25 марта, 10 и 18 мая.",
        "faq": "Вопросы и ответы",
        "q_novruz": "Сколько дней отдыхаем на Новруз в {year} году?",
        "a_novruz": "Новруз байрамы — {novruz}. Два дня праздника выпадают на выходные, поэтому нерабочими "
                    "станут ещё {transfers}. Вместе с выходными отдыхаем {long}.",
        "q_ramazan": "Когда Рамазан байрамы в {year} году?",
        "a_ramazan": "{ramazan}, по решению Кабинета министров. Вместе с 8 Марта и выходными получается {long}.",
        "q_qurban": "Когда Гурбан байрамы в {year} году?",
        "a_qurban": "{qurban}. Первый день выпадает на воскресенье, поэтому выходной переносится на {transfer}. "
                    "Отдыхаем {long}.",
        "q_work": "Сколько рабочих дней в {year} году?",
        "a_work": "{work} рабочий день и {hours} часа при пятидневной 40-часовой неделе.",
        "q_rule": "Что будет, если праздник выпал на выходной?",
        "a_rule": "По статье 105 Трудового кодекса выходной переносится на следующий рабочий день. "
                  "В {year} году так перенесены {transfers}.",
    },
    "az": {
        "base": "/az/bayram-gunleri", "section": "Bayram günləri {year}",
        "h1": "{year}-ci ildə Azərbaycanda bayram və qeyri-iş günləri",
        "title": "Bayram günləri {year}: qeyri-iş günləri, köçürülən istirahət günləri, Novruz | Gapp.az",
        "desc": "{year}-ci il üçün Azərbaycanda bayram və qeyri-iş günləri təqvimi: Novruz {novruz}, "
                "Ramazan bayramı {ramazan}, Qurban bayramı {qurban}, köçürülən istirahət günləri və uzun tətillər.",
        "next": "Növbəti bayram — {name}, {date} ({days} sonra).",
        "today": "Bu gün qeyri-iş günüdür: {name}.",
        "over": "{year}-ci ilin bayramları başa çatıb.",
        "table": "{year}-ci ilin bayram və qeyri-iş günləri", "date": "Tarix", "weekday": "Həftənin günü",
        "holiday": "Bayram", "rest": "İstirahət", "days_off": "gün ardıcıl",
        "transfer": "Köçürülən istirahət günü", "transfer_for": "{name} ilə əlaqədar",
        "mourning_note": "qeyri-iş günü, bayram deyil",
        "long": "{year}-ci ilin uzun tətilləri", "long_row": "{span}: ardıcıl {n}",
        "stats": "{year}-ci ilin iş vaxtı",
        "stats_text": "Həftədə 40 saatlıq beşgünlük iş həftəsində {year}-ci ildə {work} iş günü var, norma — {hours} saat. "
                      "Bayramqabağı günlərdə iş günü bir saat qısa olur.",
        "ramazan_link": "Ramazan təqvimi {year}: gündəlik imsak və iftar vaxtları",
        "namaz_link": "Hər gün üçün namaz vaxtı",
        "note": "Yeni il, Novruz və digər dünyəvi bayramlar Əmək Məcəlləsinin 105-ci maddəsində təsbit olunub. "
                "Ramazan və Qurban bayramlarının tarixlərini hər il Nazirlər Kabineti müəyyən edir: {year}-ci il üçün "
                "16 dekabr 2026-cı il tarixli 418 nömrəli qərar. Bayram şənbə və ya bazar gününə düşəndə istirahət "
                "günü növbəti iş gününə keçirilir. Köçürmələr və iş günlərinin sayı Əmək və Əhalinin Sosial Müdafiəsi "
                "Nazirliyinin istehsalat təqviminə görədir. Altıgünlük iş həftəsində köçürmələr fərqlidir: 25 mart, 10 və 18 may.",
        "faq": "Sual və cavablar",
        "q_novruz": "{year}-ci ildə Novruz bayramında neçə gün istirahət olacaq?",
        "a_novruz": "Novruz bayramı — {novruz}. Bayramın iki günü istirahət günlərinə düşdüyü üçün {transfers} də "
                    "qeyri-iş günü olacaq. İstirahət günləri ilə birlikdə: {long}.",
        "q_ramazan": "{year}-ci ildə Ramazan bayramı nə vaxtdır?",
        "a_ramazan": "{ramazan}, Nazirlər Kabinetinin qərarı ilə. 8 Mart və istirahət günləri ilə birlikdə: {long}.",
        "q_qurban": "{year}-ci ildə Qurban bayramı nə vaxtdır?",
        "a_qurban": "{qurban}. Birinci gün bazara düşdüyü üçün istirahət günü {transfer} tarixinə keçirilir. "
                    "İstirahət: {long}.",
        "q_work": "{year}-ci ildə neçə iş günü var?",
        "a_work": "Həftədə 40 saatlıq beşgünlük iş həftəsində {work} iş günü və {hours} saat.",
        "q_rule": "Bayram istirahət gününə düşəndə nə olur?",
        "a_rule": "Əmək Məcəlləsinin 105-ci maddəsinə görə istirahət günü növbəti iş gününə keçirilir. "
                  "{year}-ci ildə köçürülən günlər: {transfers}.",
    },
}


def path(lang: str) -> str:
    return T[lang]["base"]


def holiday_days(year: int = YEAR) -> dict[date, str]:
    """Каждый праздничный/траурный день года → ключ праздника."""
    out = {}
    for first, last, key in YEARS[year]["holidays"]:
        d = first
        while d <= last:
            out[d] = key
            d += timedelta(days=1)
    return out


def is_off(day: date, year: int = YEAR) -> bool:
    """Нерабочий день при пятидневке: выходной, праздник, день траура или перенесённый выходной."""
    return day.weekday() >= 5 or day in holiday_days(year) or day in YEARS[year]["transfers"]


def work_days(year: int = YEAR) -> int:
    d, n = date(year, 1, 1), 0
    while d.year == year:
        n += not is_off(d, year)
        d += timedelta(days=1)
    return n


def off_run(day: date, year: int = YEAR) -> tuple[date, date]:
    """Непрерывный отрезок нерабочих дней вокруг day (только внутри года)."""
    a = b = day
    while (a - timedelta(days=1)).year == year and is_off(a - timedelta(days=1), year):
        a -= timedelta(days=1)
    while (b + timedelta(days=1)).year == year and is_off(b + timedelta(days=1), year):
        b += timedelta(days=1)
    return a, b


def long_weekends(year: int = YEAR, min_days: int = 3) -> list[tuple[date, date]]:
    """Отрезки нерабочих дней от min_days, в которые входит праздник или перенос."""
    special = set(holiday_days(year)) | set(YEARS[year]["transfers"])
    runs = []
    for d in sorted(special):
        run = off_run(d, year)
        if (run[1] - run[0]).days + 1 >= min_days and run not in runs:
            runs.append(run)
    return runs


def next_holiday(today: date, year: int = YEAR):
    """(первый день, последний день, ключ) ближайшего праздника, который ещё не закончился; траур пропускаем."""
    for first, last, key in YEARS[year]["holidays"]:
        if key != "mourning" and last >= today:
            return first, last, key
    return None


def days_word(n: int, lang: str) -> str:
    if lang == "az":
        return f"{n} gün"
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} день"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} дня"
    return f"{n} дней"
