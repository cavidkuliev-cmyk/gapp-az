"""Календарь Рамазана (имсакия): имсак и ифтар по дням для городов Азербайджана.

Время берётся из расчёта намаза (gapp/namaz.py, метод Джафари). Как в календаре Управления
мусульман Кавказа (QMİ): имсак за 5 минут до азана субх, ифтар по азану магриб. Для суннитов
отдельно показан заход Солнца.

Даты 2027 года:
- начало 8 февраля — ожидаемая дата (новолуние 6 февраля; так же у Diyanet, molla.az, day.az);
  точный день QMİ объявляет фетвой после наблюдения луны;
- Рамазан байрамы 9–10 марта — решение Кабинета министров № 418 от 16 декабря 2026 года,
  поэтому в таблице 29 дней (8 февраля – 8 марта).

Чтобы выпустить следующий год, добавьте строку в YEARS: начало, число дней поста, дни байрама.
Адреса: ru /ramazan и /ramazan/{город}; az /az/ramazan и /az/ramazan/{şəhər}.
"""
from datetime import date, datetime, timedelta

from . import namaz

IMSAK_BEFORE_FAJR = 5                      # минут, как в календаре QMİ

YEARS = {
    2027: {"start": date(2027, 2, 8), "days": 29, "bayram": (date(2027, 3, 9), date(2027, 3, 10))},
}
YEAR = max(YEARS)                          # год, который показывает страница
QADR = (19, 21, 23)                        # ночи Кадр у шиитов; у суннитов чаще 27-я ночь

T = {
    "ru": {
        "base": "/ramazan", "section": "Рамазан {year}",
        "h1": "Календарь Рамазана {year} в {city}: время имсака и ифтара",
        "title": "Рамазан (Рамадан) {year} в {city}: календарь имсака и ифтара по дням, начало {start} | Gapp.az",
        "desc": "Календарь Рамазана {year} для {city_gen}: время имсака и ифтара на все {days} дней поста. "
                "Начало {start}, Рамазан байрамы {bayram}. Ночи Кадр.",
        "before": "До начала Рамазана {days}. Первый день поста — {start}.",
        "during": "Сегодня {n}-й день Рамазана. Имсак в {imsak}, ифтар в {iftar}.",
        "bayram_now": "Сегодня Рамазан байрамы. Байрам мубарек!",
        "after": "Рамазан {year} завершился. Время намаза на каждый день — на странице «{link}».",
        "dates": "Главные даты", "start_l": "Начало поста (первый день)", "start_note": "ожидается, точную дату объявит Управление мусульман Кавказа",
        "qadr_l": "Ночи Кадр", "qadr27_l": "27-я ночь (у суннитов)", "night": "ночь на {date}",
        "bayram_l": "Рамазан байрамы", "bayram_note": "нерабочие дни по решению Кабинета министров",
        "table": "Календарь имсака и ифтара", "day": "День", "date": "Дата",
        "imsak": "Имсак", "fajr": "Субх", "iftar": "Ифтар (магриб)", "sunset": "Заход солнца",
        "cities": "Календарь Рамазана в других городах", "namaz": "Время намаза в {city} на каждый день",
        "note": "Имсак — конец сухура, за 5 минут до азана субх. Ифтар — по азану магриб (метод Джафари); "
                "сунниты разговляются на закате, он показан отдельно. Время рассчитано по координатам "
                "города и может отличаться от календаря Управления мусульман Кавказа и азана в вашей мечети "
                "на 1–3 минуты. Если начало Рамазана объявят на день раньше или позже, таблица сдвинется.",
        "faq": "Вопросы и ответы",
        "q_start": "Когда начинается Рамазан (Рамадан) в {year} году?",
        "a_start": "Первый день поста ожидается {start} ({weekday}). Первый сухур — в ночь на {start}. "
                   "Точную дату после наблюдения луны объявляет Управление мусульман Кавказа.",
        "q_bayram": "Когда Рамазан байрамы в {year} году?",
        "a_bayram": "{bayram}. Это нерабочие дни в Азербайджане по решению Кабинета министров.",
        "q_qadr": "Когда ночи Кадр в {year} году?",
        "a_qadr": "Ночи Кадр — {nights}. У суннитов чаще всего отмечают 27-ю ночь: {n27}.",
        "q_iftar": "Во сколько ифтар в {city} в первый день Рамазана?",
        "a_iftar": "{start}: имсак в {imsak}, ифтар в {iftar} (азан магриб), заход солнца в {sunset}.",
    },
    "az": {
        "base": "/az/ramazan", "section": "Ramazan {year}",
        "h1": "{city} Ramazan təqvimi {year}: imsak və iftar vaxtları",
        "title": "Ramazan {year} {city}: imsakiyyə, imsak və iftar vaxtı, {start} başlayır | Gapp.az",
        "desc": "{city} üçün {year} Ramazan təqvimi (imsakiyyə): orucun {days} günü üçün imsak və iftar vaxtları. "
                "Başlanğıc {start}, Ramazan bayramı {bayram}. Qədr gecələri.",
        "before": "Ramazan ayına {days} qalıb. Orucun ilk günü — {start}.",
        "during": "Bu gün Ramazanın {n}-ci günüdür. İmsak {imsak}, iftar {iftar}.",
        "bayram_now": "Bu gün Ramazan bayramıdır. Bayramınız mübarək!",
        "after": "Ramazan {year} başa çatıb. Hər günün namaz vaxtları «{link}» səhifəsindədir.",
        "dates": "Əsas tarixlər", "start_l": "Orucun ilk günü", "start_note": "gözlənilir, dəqiq tarixi Qafqaz Müsəlmanları İdarəsi elan edəcək",
        "qadr_l": "Qədr gecələri", "qadr27_l": "27-ci gecə (sünnilərdə)", "night": "{date} gecəsi",
        "bayram_l": "Ramazan bayramı", "bayram_note": "Nazirlər Kabinetinin qərarı ilə qeyri-iş günləri",
        "table": "İmsak və iftar təqvimi", "day": "Gün", "date": "Tarix",
        "imsak": "İmsak", "fajr": "Sübh", "iftar": "İftar (məğrib)", "sunset": "Günəşin batması",
        "cities": "Digər şəhərlərin Ramazan təqvimi", "namaz": "{city} namaz vaxtı hər gün üçün",
        "note": "İmsak — sahurun sonu, sübh azanından 5 dəqiqə əvvəl. İftar — məğrib azanı ilə (Cəfəri metodu); "
                "sünnilər günəş batanda iftar edir, bu vaxt ayrıca göstərilib. Vaxtlar şəhərin koordinatlarına "
                "görə hesablanıb və Qafqaz Müsəlmanları İdarəsinin təqvimindən və məsciddə azan vaxtından "
                "1–3 dəqiqə fərqlənə bilər. Ramazanın başlanğıcı bir gün tez və ya gec elan edilsə, cədvəl sürüşəcək.",
        "faq": "Sual və cavablar",
        "q_start": "{year}-ci ildə Ramazan ayı nə vaxt başlayır?",
        "a_start": "Orucun ilk günü {start} ({weekday}) gözlənilir. İlk sahur {start} gecəsidir. "
                   "Dəqiq tarixi ayın görünməsindən sonra Qafqaz Müsəlmanları İdarəsi elan edir.",
        "q_bayram": "{year}-ci ildə Ramazan bayramı nə vaxtdır?",
        "a_bayram": "{bayram}. Nazirlər Kabinetinin qərarı ilə bu günlər Azərbaycanda qeyri-iş günləridir.",
        "q_qadr": "{year}-ci ildə Qədr gecələri nə vaxtdır?",
        "a_qadr": "Qədr gecələri — {nights}. Sünnilər əsasən 27-ci gecəni qeyd edir: {n27}.",
        "q_iftar": "Ramazanın ilk günü {city} iftar saat neçədədir?",
        "a_iftar": "{start}: imsak {imsak}, iftar {iftar} (məğrib azanı), günəşin batması {sunset}.",
    },
}

# Склонения для «для Баку» (родительный падеж); где не задано — как в предложном/именительном.
RU_GEN = {"gence": "Гянджи", "sumqayit": "Сумгайыта", "mingecevir": "Мингячевира", "naxcivan": "Нахчывана",
          "lenkeran": "Ленкорани", "quba": "Губы", "qusar": "Гусара", "xacmaz": "Хачмаза", "qebele": "Габалы",
          "zaqatala": "Загаталы", "semkir": "Шамкира", "qazax": "Газаха", "yevlax": "Евлаха", "berde": "Барды",
          "sirvan": "Ширвана", "sabirabad": "Сабирабада", "salyan": "Сальяна", "astara": "Астары", "susa": "Шуши"}


def path(slug: str, lang: str) -> str:
    return T[lang]["base"] if slug == namaz.DEFAULT else f"{T[lang]['base']}/{slug}"


def city_gen(slug: str) -> str:
    return RU_GEN.get(slug, namaz.BY_SLUG[slug][2])


def day_times(slug: str, day: date) -> dict[str, datetime]:
    t = namaz.city_times(slug, day)
    return {"imsak": t["fajr"] - timedelta(minutes=IMSAK_BEFORE_FAJR), "fajr": t["fajr"],
            "iftar": t["maghrib"], "sunset": t["sunset"]}


def days(year: int = YEAR) -> list[date]:
    y = YEARS[year]
    return [y["start"] + timedelta(days=n) for n in range(y["days"])]


def night_before(year: int, n: int) -> date:
    """Ночь перед n-м днём поста: вечер предыдущего дня → утро этого дня. Возвращает сам день."""
    return YEARS[year]["start"] + timedelta(days=n - 1)


def status(today: date, year: int = YEAR) -> tuple[str, int]:
    """before (сколько дней до начала), during (номер дня), bayram или after."""
    y = YEARS[year]
    if today < y["start"]:
        return "before", (y["start"] - today).days
    n = (today - y["start"]).days + 1
    if n <= y["days"]:
        return "during", n
    if today <= y["bayram"][-1]:
        return "bayram", 0
    return "after", 0


def days_word(n: int, lang: str) -> str:
    if lang == "az":
        return f"{n} gün"
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} день"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} дня"
    return f"{n} дней"
