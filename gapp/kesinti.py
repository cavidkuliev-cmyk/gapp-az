"""Страницы раздела плановых отключений света, воды и газа в Баку (данные: gapp/outages.py).

Адреса латиницей без диакритики, без слэша в конце, как на всём сайте:
  az: /az/kesinti, /az/kesinti/bu-gun, /az/kesinti/sabah, /az/kesinti/isiq|su|qaz,
      /az/kesinti/baki/{rayon}, /az/kesinti/baki/{rayon}/{qesebe}, /az/kesinti/2026-12-14,
      /az/kesinti/{xidmet}/{2026-12-14-rayon-kuce}
  ru: то же под /otklyucheniya: segodnya, zavtra, svet|voda|gaz, baku/{rayon}...
Записи показываются со словом «объявлено» и ссылками на заметки-источники.
"""
import json
from datetime import date, datetime, timedelta, timezone

from . import config, places

TZ = timezone(timedelta(hours=4))
HISTORY_DAYS = 30           # сколько прошедших дней показывать на страницах услуги, района и посёлка
INDEX_DAYS = 90             # район или посёлок без записей за этот срок закрыт от индексации

SERVICE_SLUGS = {"az": {"isiq": "isiq", "su": "su", "qaz": "qaz"},
                 "ru": {"isiq": "svet", "su": "voda", "qaz": "gaz"}}

T = {
    "az": {
        "base": "/az/kesinti", "today": "bu-gun", "tomorrow": "sabah", "city": "baki",
        "section": "Kəsintilər", "section_h": "Bakıda işıq, su və qaz kəsintiləri",
        "service": {"isiq": "İşıq", "su": "Su", "qaz": "Qaz"},
        "service_off": {"isiq": "işıq olmayacaq", "su": "su olmayacaq", "qaz": "qaz olmayacaq"},
        "today_word": "Bu gün", "tomorrow_word": "Sabah",
        "title_section": "Bakıda işıq, su və qaz kəsintiləri: bu gün və sabah | Gapp.az",
        "desc_section": "Bakıda planlı işıq, su və qaz kəsintiləri: bu gün və sabah hansı küçələrdə və saat neçədə, "
                        "rayonlar üzrə. Azərişıq, Azəriqaz və su xidmətinin elanları əsasında.",
        "title_day_rel": "{word} ({date}) Bakıda işıq, su və qaz olmayacaq ünvanlar | Gapp.az",
        "desc_day_rel": "{word}, {date} Bakıda planlı işıq, su və qaz kəsintiləri elan olunan küçələr və saatlar, "
                        "rayonlar üzrə.",
        "title_day": "{date} Bakıda işıq, su və qaz kəsintiləri | Gapp.az",
        "title_service": "Bakıda {off}: planlı kəsinti elan olunan ünvanlar | Gapp.az",
        "desc_service": "Bakıda {off}: yaxın günlər üçün elan olunan planlı kəsintilər, küçələr və saatlar.",
        "title_place": "{place}: işıq, su və qaz kəsintiləri | Gapp.az",
        "desc_place": "{place}: planlı işıq, su və qaz kəsintiləri, küçələr və saatlar, son {days} gün.",
        "title_one": "{date}, {place}: {off} | Gapp.az",
        "district": "{name} rayonu", "settlement": "{name} qəsəbəsi", "unknown": "Bakı (rayon göstərilməyib)",
        "announced": "Elan olunub", "hours": "Saat", "from": "{t}-dan", "streets": "Küçələr", "houses": "Evlər",
        "reason": "Səbəb", "agency": "Elan edən", "sources": "Mənbə", "disputed": "Mənbələrdə tarix və ya saat fərqlidir",
        "qeza": "qəza", "multi_day": "{a} – {b}",
        "empty_today": "Bu gün üçün Bakıda planlı kəsinti elan olunmayıb.",
        "empty_tomorrow": "Sabah üçün Bakıda planlı kəsinti hələ elan olunmayıb.",
        "empty": "Bu müddətdə planlı kəsinti elan olunmayıb.",
        "settlements": "Qəsəbələr", "see_tomorrow": "Sabah üçün elanlar →",
        "upcoming": "Yaxın günlər", "past": "Son {days} gün", "districts": "Rayonlar", "services": "Xidmətlər",
        "note": "Planlı kəsintilər Azərişıq, Azəriqaz və su təchizatı xidmətinin xəbər saytlarında dərc olunan "
                "elanları əsasında. Qəza kəsintiləri bura düşməyə bilər. Dəqiq məlumat üçün: Azərişıq 199, "
                "Azəriqaz 104.",
        "osm": "Küçə adları: © OpenStreetMap iştirakçıları",
        "story_box": "Bu elan Gapp.az-ın kəsintilər bölməsində",
        "all": "Bütün kəsintilər",
    },
    "ru": {
        "base": "/otklyucheniya", "today": "segodnya", "tomorrow": "zavtra", "city": "baku",
        "section": "Отключения", "section_h": "Отключения света, воды и газа в Баку",
        "service": {"isiq": "Свет", "su": "Вода", "qaz": "Газ"},
        "service_off": {"isiq": "отключение света", "su": "отключение воды", "qaz": "отключение газа"},
        "today_word": "Сегодня", "tomorrow_word": "Завтра",
        "title_section": "Отключения света, воды и газа в Баку сегодня и завтра | Gapp.az",
        "desc_section": "Плановые отключения света, воды и газа в Баку: где и во сколько сегодня и завтра, по районам. "
                        "По объявлениям Азеришыг, Азеригаз и службы водоснабжения.",
        "title_day_rel": "Отключения света, воды и газа в Баку {word_l}, {date} | Gapp.az",
        "desc_day_rel": "{word}, {date}: объявленные плановые отключения света, воды и газа в Баку, улицы и часы "
                        "по районам.",
        "title_day": "Отключения света, воды и газа в Баку {date} | Gapp.az",
        "title_service": "{Off} в Баку: адреса плановых отключений | Gapp.az",
        "desc_service": "{Off} в Баку: объявленные плановые отключения на ближайшие дни, улицы и часы.",
        "title_place": "Отключения света, воды и газа: {place} | Gapp.az",
        "desc_place": "{place}: плановые отключения света, воды и газа, улицы и часы за последние {days} дней.",
        "title_one": "{Off}: {place}, {date} | Gapp.az",
        "district": "{name} район", "settlement": "посёлок {name}", "unknown": "Баку (район не указан)",
        "announced": "Объявлено", "hours": "Часы", "from": "с {t}", "streets": "Улицы", "houses": "Дома",
        "reason": "Причина", "agency": "Объявил", "sources": "Источник", "disputed": "Даты или часы в источниках расходятся",
        "qeza": "авария", "multi_day": "{a} – {b}",
        "empty_today": "На сегодня плановых отключений в Баку не объявлено.",
        "empty_tomorrow": "На завтра плановых отключений в Баку пока не объявлено.",
        "empty": "За этот период плановых отключений не объявлено.",
        "settlements": "Посёлки", "see_tomorrow": "Объявления на завтра →",
        "upcoming": "Ближайшие дни", "past": "Последние {days} дней", "districts": "Районы", "services": "Услуги",
        "note": "Плановые отключения по объявлениям Азеришыг, Азеригаз и службы водоснабжения, опубликованным "
                "новостными сайтами. Аварийные отключения сюда могут не попасть. Уточнить: Азеришыг 199, "
                "Азеригаз 104.",
        "osm": "Названия улиц: © участники OpenStreetMap",
        "story_box": "Это объявление в разделе отключений Gapp.az",
        "all": "Все отключения",
    },
}


AGENCY_RU = {"Azərişıq": "Азеришыг", "Azəriqaz İB": "ПО «Азеригаз»", "Azərsu": "Азерсу",
             "Su Təchizatı Xidməti (ADSEA)": "служба водоснабжения (Агентство водных ресурсов)"}


def today(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(TZ).date()


def date_label(day: date, lang: str) -> str:
    return f"{day.day} {config.I18N[lang]['months'][day.month - 1]}"


def district_name(slug: str, lang: str) -> str:
    place = places.districts().get(slug)
    if not place:
        return T[lang]["unknown"]
    return T[lang]["district"].format(name=place.ru if lang == "ru" else place.az)


def settlement_name(slug: str, lang: str) -> str:
    place = places.settlements().get(slug)
    return T[lang]["settlement"].format(name=place.ru if lang == "ru" else place.az) if place else slug


def place_label(row, lang: str) -> str:
    """«Badamdar qəsəbəsi, Səbail rayonu» / «посёлок Бадамдар, Сабаильский район»."""
    parts = []
    if row["settlement"]:
        parts.append(settlement_name(row["settlement"], lang))
    parts.append(district_name(row["district"], lang))
    return ", ".join(parts)


def short_place(row, lang: str) -> str:
    if row["settlement"]:
        place = places.settlements().get(row["settlement"])
        if place:
            return place.ru if lang == "ru" else place.az
    place = places.districts().get(row["district"])
    if place:
        return district_name(row["district"], lang)
    return "Баку" if lang == "ru" else "Bakı"


# --- Адреса ------------------------------------------------------------------------------------------

def base(lang: str) -> str:
    return T[lang]["base"]


def service_path(service: str, lang: str) -> str:
    return f"{base(lang)}/{SERVICE_SLUGS[lang][service]}"


def outage_path(row, lang: str) -> str:
    return f"{service_path(row['service'], lang)}/{row['slug']}"


def district_path(slug: str, lang: str) -> str:
    return f"{base(lang)}/{T[lang]['city']}/{slug}"


def settlement_path(district: str, slug: str, lang: str) -> str:
    return f"{district_path(district, lang)}/{slug}"


def day_path(day: date, lang: str) -> str:
    return f"{base(lang)}/{day.isoformat()}"


def service_from_slug(slug: str, lang: str) -> str | None:
    return next((s for s, v in SERVICE_SLUGS[lang].items() if v == slug), None)


# --- Данные ------------------------------------------------------------------------------------------

def _rows(conn, where: str, params: tuple) -> list:
    return conn.execute(
        f"SELECT * FROM outages WHERE hidden = 0 AND {where} "
        "ORDER BY day, (time_from = ''), time_from, service, district, settlement", params).fetchall()


def for_day(conn, day: date) -> list:
    d = day.isoformat()
    return _rows(conn, "day <= ? AND day_end >= ?", (d, d))


def for_range(conn, start: date, end: date, extra: str = "", params: tuple = ()) -> list:
    return _rows(conn, "day <= ? AND day_end >= ?" + extra, (end.isoformat(), start.isoformat(), *params))


def sources(conn, ids: list[int]) -> dict[int, list]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out: dict[int, list] = {}
    for r in conn.execute(f"SELECT * FROM outage_sources WHERE outage_id IN ({marks}) ORDER BY published_at",
                          ids).fetchall():
        out.setdefault(r["outage_id"], []).append(r)
    return out


def view(conn, rows: list, lang: str) -> list[dict]:
    """Записи в виде, удобном шаблону."""
    srcs = sources(conn, [r["id"] for r in rows])
    t = T[lang]
    out = []
    for r in rows:
        matched = json.loads(r["streets_matched"] or "[]") or [{"raw": s} for s in json.loads(r["streets"])]
        streets = [m.get(lang) or m["raw"] for m in matched]
        day, day_end = date.fromisoformat(r["day"]), date.fromisoformat(r["day_end"])
        if r["time_from"] and r["time_to"]:
            hours = f"{r['time_from']}–{r['time_to']}"
        elif r["time_from"]:
            hours = t["from"].format(t=r["time_from"])
        else:
            hours = ""
        days = date_label(day, lang) if day == day_end else t["multi_day"].format(
            a=date_label(day, lang), b=date_label(day_end, lang))
        own = [s for s in srcs.get(r["id"], []) if s["lang"] == lang] or srcs.get(r["id"], [])
        out.append({
            "row": r, "id": r["id"], "service": r["service"], "service_name": t["service"][r["service"]],
            "path": outage_path(r, lang), "place": place_label(r, lang), "short_place": short_place(r, lang),
            "district": r["district"], "settlement": r["settlement"],
            "streets": streets, "osm": any("az" in m for m in matched), "houses": r["houses"],
            "reason": r["reason_ru"] if lang == "ru" else r["reason_az"], "agency": AGENCY_RU.get(r["agency"], r["agency"]) if lang == "ru" else r["agency"],
            "hours": hours, "days": days, "day": day, "disputed": bool(r["disputed"]), "qeza": r["kind"] == "qeza",
            "sources": own[:6],
        })
    return out


def by_district(items: list[dict]) -> list[tuple[str, str, list[dict]]]:
    """[(slug района, название, записи)] в порядке справочника; без района — в конце."""
    groups: dict[str, list] = {}
    for item in items:
        groups.setdefault(item["district"], []).append(item)
    order = list(places.districts()) + [""]
    return [(slug, item_list[0]["place"].split(", ")[-1], item_list)
            for slug in order if (item_list := groups.get(slug))]


def has_recent(conn, column: str, value: str, now: datetime | None = None) -> bool:
    since = (today(now) - timedelta(days=INDEX_DAYS)).isoformat()
    return bool(conn.execute(f"SELECT 1 FROM outages WHERE hidden = 0 AND {column} = ? AND day_end >= ? LIMIT 1",
                             (value, since)).fetchone())


def for_articles(conn, article_ids: list[int]) -> list:
    """Записи отключений, собранные из этих заметок (для блока на странице новости)."""
    if not article_ids:
        return []
    marks = ",".join("?" * len(article_ids))
    return conn.execute(
        f"SELECT DISTINCT o.* FROM outages o JOIN outage_sources s ON s.outage_id = o.id "
        f"WHERE o.hidden = 0 AND s.article_id IN ({marks}) ORDER BY o.day, o.district LIMIT 12", article_ids).fetchall()


def sitemap_paths(conn, now: datetime | None = None) -> list[tuple[str, str]]:
    """[(адрес, lastmod)] страниц раздела для sitemap.xml."""
    out = []
    since = (today(now) - timedelta(days=INDEX_DAYS)).isoformat()
    for lang in ("az", "ru"):
        t = T[lang]
        out += [(base(lang), ""), (f"{base(lang)}/{t['today']}", ""), (f"{base(lang)}/{t['tomorrow']}", "")]
        out += [(service_path(s, lang), "") for s in SERVICE_SLUGS[lang]]
        for r in conn.execute("SELECT DISTINCT district FROM outages WHERE hidden = 0 AND district != '' "
                              "AND day_end >= ?", (since,)):
            out.append((district_path(r[0], lang), ""))
        for r in conn.execute("SELECT DISTINCT district, settlement FROM outages WHERE hidden = 0 "
                              "AND settlement != '' AND day_end >= ?", (since,)):
            out.append((settlement_path(r[0], r[1], lang), ""))
        for r in conn.execute("SELECT DISTINCT day FROM outages WHERE hidden = 0 AND day >= ?", (since,)):
            out.append((day_path(date.fromisoformat(r[0]), lang), ""))
        for r in conn.execute("SELECT * FROM outages WHERE hidden = 0 AND day_end >= ? ORDER BY day DESC LIMIT 3000",
                              (since,)):
            out.append((outage_path(r, lang), r["updated_at"]))
    return out
