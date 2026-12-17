"""Раздел отключений: распознавание заметок, даты, часы, места, улицы, склейка дублей."""
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from gapp import config, db, outages, places
from gapp.collector import ingest

PUB = datetime(2026, 7, 3, 3, 50, tzinfo=timezone.utc)          # 07:50 по Баку

FOUR = """Bu gün Bakının dörd rayonunun bəzi ərazilərində elektrik enerjisinin verilişində fasilə olacaq.
"Report" xəbər verir ki, bu barədə "Azərişıq" ASC məlumat yayıb.
Məlumata görə, Səbail RETSİ-nin Badamdar qəsəbəsində İ.Ağayev küçəsi və 20-ci sahənin bir hissəsində təmir işləri ilə əlaqədar saat 09:00-dan 12:00-dək elektrik enerjisi verilməyəcək.
Pirallahı RETSİ-nin Zirə qəsəbəsində 1, 2, 3 saylı binalar və K.Rzayev küçəsi saat 09:00-dan 12:00-dək enerjisiz qalacaq.
Nizami RETSİ-nin ərazisində R.Rüstəmov küçəsi və Q.Qarayev prospektinin bir hissəsi saat 10:00-dan 13:00-dək elektrik enerjisi ilə təmin olunmayacaq.
Xətai RETSİ ərazisində hava xətlərinin yenidənqurulması ilə əlaqədar P.Həşimov və Zeytun küçələrində saat 10:00-dan 13:00-dək fasilə olacaq."""

GAS = ("Dekabrın 29-da saat 10:00-dan Səbail rayonunun Badamdar şossesi, Nəsimi rayonunun S.Vurğun küçəsi və "
       "Yasamal rayonunun Ş.Mehdiyev küçəsində qaz verilməyəcək. Bu barədə SOCAR-ın \"Azəriqaz\" İB məlumat yayıb.")

GAS_RU = ("Завтра, 15 декабря, с 10:00 до 17:00 в связи с ремонтными работами будет прекращена подача газа на "
          "улицах Ландау и Ш.Мехтиева Ясамальского района. Об этом сообщили в ПО «Азеригаз».")


@pytest.mark.parametrize("title, expected", [
    ("Bakının dörd rayonunun bəzi ərazilərində işıq olmayacaq", ["isiq"]),
    ("Sabah Lökbatan qəsəbəsində su kəsiləcək", ["su"]),
    ("Yasamalın bəzi ərazilərində qaz olmayacaq", ["qaz"]),
    ("Bakının bəzi ərazilərində elektrik enerjisinin verilişində fasilə olacaq", ["isiq"]),
    ("İçməli su problemi yaşanacaq", ["su"]),
    ("İşıq xəbərdarlığı: bu ərazilərdə 4 saat fasilə olacaq", ["isiq"]),
    ("В Баку отключат электричество", ["isiq"]),
    ("В Хатаинском районе отключили газ", ["qaz"]),
    ("Завтра в ряде районов не будет воды", ["su"]),
    ("Borcu olanların işığı kəsiləcək", []),
    ("Prezident yeni qanunu imzaladı", []),
    ("Светофоры отключат на проспекте", []),
])
def test_title_detection(title, expected):
    assert outages.services_in_title(title) == expected


def test_places_strict_names():
    assert [p.slug for _, p in places.find("Nizami küçəsində yol bağlanacaq")] == []
    assert [p.slug for _, p in places.find("Nizami rayonunda")] == ["nizami"]
    assert [p.slug for _, p in places.find("Xətaidə işıq olmayacaq")] == ["xatai"]
    assert [p.slug for _, p in places.find("qalan ərazilərdə")] == []
    assert [p.slug for _, p in places.find("Qala qəsəbəsində")] == ["qala"]
    assert [p.slug for _, p in places.find("в Хатаинском районе и в посёлке Бина")] == ["xatai", "bina"]
    assert [p.slug for _, p in places.find("Binəqədi rayonu")] == ["binaqadi"]


def test_four_districts_note():
    note = outages.parse_note("Bakının dörd rayonunun bəzi ərazilərində işıq olmayacaq", FOUR, PUB)
    assert note.services == ["isiq"] and note.agency["isiq"] == "Azərişıq"
    assert note.day == date(2026, 7, 3) and not note.disputed
    got = [(s.district, s.settlement, s.start, s.end) for s in note.segments]
    assert got == [("sabail", "badamdar", "09:00", "12:00"), ("xazar", "zira", "09:00", "12:00"),
                   ("nizami", "", "10:00", "13:00"), ("xatai", "", "10:00", "13:00")]
    assert note.segments[0].streets == ["İ.Ağayev küçəsi"]
    assert note.segments[2].streets == ["R.Rüstəmov küçəsi", "Q.Qarayev prospekti"]
    assert note.segments[3].streets == ["P.Həşimov küçəsi", "Zeytun küçəsi"]
    assert note.segments[3].reason_ru == "модернизация сети"


def test_streets_split_by_district():
    note = outages.parse_note("Sabah Bakının bir çox ərazilərində qaz olmayacaq", GAS,
                              datetime(2025, 12, 28, 19, 52, tzinfo=timezone.utc))
    assert note.day == date(2025, 12, 29) and not note.disputed
    got = {s.district: s.streets for s in note.segments}
    assert got["nasimi"] == ["S.Vurğun küçəsi"] and got["yasamal"] == ["Ş.Mehdiyev küçəsi"]
    assert note.agency["qaz"] == "Azəriqaz İB"


def test_conflicting_dates_are_disputed():
    text = GAS.replace("Dekabrın 29-da", "Dekabrın 30-da")
    note = outages.parse_note("Sabah Bakının bir çox ərazilərində qaz olmayacaq", text,
                              datetime(2025, 12, 28, 19, 52, tzinfo=timezone.utc))
    assert note.day == date(2025, 12, 30) and note.disputed            # «sabah» = 29-е, в тексте 30-е


def test_russian_note():
    note = outages.parse_note("В Ясамальском районе завтра не будет газа", GAS_RU,
                              datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc))
    seg = note.segments[0]
    assert (seg.district, seg.day, seg.start, seg.end) == ("yasamal", date(2026, 12, 15), "10:00", "17:00")
    assert seg.streets == ["улица Ландау", "улица Ш.Мехтиева"]
    assert seg.reason_ru == "ремонтные работы" and note.agency["qaz"] == "Azəriqaz İB"


def test_water_note_without_streets():
    note = outages.parse_note(
        "Sabah Lökbatan qəsəbəsində su kəsiləcək",
        "Sabah Qaradağ rayonunun Lökbatan qəsəbəsində su təchizatı məhdudlaşdırılacaq. Birləşmiş Su Təchizatı "
        "Xidmətindən bildirilib ki, işlər martın 6-da saat 00:00-da başlanacaq.",
        datetime(2026, 3, 5, 5, 20, tzinfo=timezone.utc))
    seg = note.segments[0]
    assert (seg.district, seg.settlement, seg.day, seg.start) == ("qaradag", "lokbatan", date(2026, 3, 6), "00:00")
    assert note.agency["su"] == "Su Təchizatı Xidməti (ADSEA)"


def test_not_baku_is_skipped():
    assert outages.parse_note("Gəncədə qaz olmayacaq", "Gəncə şəhərinin bəzi küçələrində qaz olmayacaq.", PUB) is None


def test_dates_and_times():
    pub = date(2026, 12, 28)
    assert outages.find_dates("15-17 dekabr", pub) == []                        # слишком давно
    assert outages.find_dates("2-4 yanvar tarixlərində", pub) == [(date(2027, 1, 2), date(2027, 1, 4))]
    assert outages.find_dates("29.12.2026 tarixində", pub) == [(date(2026, 12, 29), date(2026, 12, 29))]
    assert outages.find_times("saat 10-dan 14-dək") == [("10:00", "14:00")]
    assert outages.find_times("09.00-12.00 arası") == [("09:00", "12:00")]
    assert outages.find_times("29.12.2026 saat 11:00-dan başlayaraq") == [("11:00", "")]


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    c = db.connect()
    c.execute("INSERT INTO sources(id, name, site, lang) VALUES(1, 'Report (az)', 'https://report.az', 'az')")
    c.execute("INSERT INTO sources(id, name, site, lang) VALUES(2, 'APA (az)', 'https://apa.az', 'az')")
    c.execute("INSERT INTO sources(id, name, site, lang) VALUES(3, 'Report', 'https://report.az/ru', 'ru')")
    c.commit()
    yield c
    c.close()


def _article(conn, source_id, url, title, body, published, now):
    item = {"title": title, "url": url, "summary": "", "image": "", "rubric": "raznoe",
            "published_at": published, "body": body}
    ingest(conn, source_id, item, now)
    conn.commit()


def test_run_stores_and_merges_duplicates(conn):
    now = PUB + timedelta(hours=1)
    _article(conn, 1, "https://report.az/energetika/a", "Bakının dörd rayonunun bəzi ərazilərində işıq olmayacaq",
             FOUR, PUB, now)
    _article(conn, 2, "https://apa.az/b", "Bakıda bəzi ərazilərdə işıq olmayacaq - SİYAHI",
             FOUR.replace("Səbail RETSİ-nin Badamdar", "Badamdar"), PUB + timedelta(minutes=20), now)
    _article(conn, 3, "https://report.az/ru/c", "Новость о футболе", "Текст", PUB, now)
    stats = outages.run(conn, now)
    assert stats["outages_new_notes"] == 2
    rows = conn.execute("SELECT * FROM outages ORDER BY id").fetchall()
    assert len(rows) == 4                                   # дубли склеены
    assert {r["slug"] for r in rows} >= {"2026-07-03-badamdar-i-agayev-kucesi"}
    srcs = conn.execute("SELECT COUNT(*) FROM outage_sources WHERE outage_id = ?", (rows[0]["id"],)).fetchone()[0]
    assert srcs == 2
    assert outages.run(conn, now)["outages_new_notes"] == 0        # второй раз не разбирается


def test_run_waits_for_body(conn):
    now = PUB + timedelta(minutes=5)
    _article(conn, 1, "https://report.az/energetika/a", "Bakının dörd rayonunun bəzi ərazilərində işıq olmayacaq",
             "", PUB, now)
    assert outages.run(conn, now)["outages_new_notes"] == 0
    assert outages.run(conn, now + timedelta(hours=1))["outages_new_notes"] == 1


class FakeMessages:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=self.reply)])


def test_ai_streets_are_checked_against_text():
    note = outages.parse_note("Bakının dörd rayonunun bəzi ərazilərində işıq olmayacaq", FOUR, PUB)
    reply = json.dumps({"parts": [
        {"n": 1, "streets": ["İ.Ağayev küçəsi", "20-ci sahə", "Nizami küçəsi"], "houses": "",
         "reason_az": "təmir işləri", "reason_ru": "ремонтные работы"},
        {"n": 2, "streets": ["K.Rzayev küçəsi"], "houses": "1, 2, 3 saylı binalar", "reason_az": "", "reason_ru": ""},
        {"n": 9, "streets": ["Uydurma küçəsi"], "houses": "", "reason_az": "", "reason_ru": ""},
    ]})
    client = SimpleNamespace(messages=FakeMessages(reply))
    assert outages.enrich_with_ai(client, "t", note)
    assert note.segments[0].streets == ["İ.Ağayev küçəsi", "20-ci sahə"]          # выдуманная улица отброшена
    assert note.segments[1].houses == "1, 2, 3 saylı binalar"
    call = client.messages.calls[0]
    assert call["model"] == config.OUTAGES_MODEL
    assert call["output_config"]["format"]["type"] == "json_schema"


# --- Случаи из проверки на сервере 13.12.2026 (--scan 7) ---

def test_district_and_settlement_are_one_segment():
    note = outages.parse_note(
        "Badamdar qəsəbəsində qaz olmayacaq",
        "Bu gün Səbail rayonunun bəzi ərazilərində qaz verilməyəcək.\n"
        "Azəriqaz İB-dən bildirilib ki, təmir işləri ilə əlaqədar saat 10:00-dan Badamdar qəsəbəsində "
        "qazın verilişi dayandırılacaq.", PUB)
    assert [(s.district, s.settlement, s.start) for s in note.segments] == [("sabail", "badamdar", "10:00")]
    assert note.kind == "plan"


def test_two_day_water_works_are_a_range_not_disputed():
    note = outages.parse_note(
        "Sabah Bakının iki qəsəbəsində su olmayacaq",
        "Səbail rayonunun Şıxov və Bibiheybət qəsəbələrində dekabrın 9-u saat 10:00-dan dekabrın 10-u saat "
        "18:00-dək içməli suyun verilməsində fasilə olacaq. Bu barədə Su Ehtiyatları Agentliyindən bildirilib.",
        datetime(2026, 12, 8, 14, 48, tzinfo=timezone.utc))
    assert (note.day, note.day_end, note.disputed, note.kind) == (date(2026, 12, 9), date(2026, 12, 10), False, "plan")
    assert {s.settlement for s in note.segments} == {"sixov", "bibiheybat"}
    assert (note.segments[0].start, note.segments[0].end) == ("10:00", "18:00")
    assert note.agency["su"] == "Su Təchizatı Xidməti (ADSEA)"


@pytest.mark.parametrize("title, body", [
    ("Cəlilabadın bəzi ərazilərində qaz olmayacaq – Saat açıqlandı",
     "Baku.ws xəbər verir ki, sabah saat 14:00-dan qaz verilməyəcək."),
    ("Atyalı və Nübar qəsəbələrində işıq problemi", "Baku.ws xəbər verir ki, sakinlər evlərini isidə bilmir."),
    ("В Агсу грузовик повалил электростолб, сёла остались без света", "Сураханский сельчанин рассказал..."),
    ("Пожар на ГЭС оставил часть Еревана без света", "В Баку об этом сообщили..."),
])
def test_regions_and_baku_ws_are_skipped(title, body):
    assert outages.parse_note(title, body, PUB) is None


def test_emergency_kind_from_title():
    assert outages.find_kind("Zaqatalanın qazı kəsildi") == "qeza"
    assert outages.find_kind("Sabah Səbaildə su olmayacaq") == "plan"


def test_district_only_note_merges_with_settlement_note(conn):
    now = PUB + timedelta(hours=1)
    _article(conn, 1, "https://report.az/energetika/q1", "Səbail rayonunda qaz olmayacaq",
             "Sabah Bakının Səbail rayonunda qaz olmayacaq. Bu barədə Azəriqaz İB məlumat yayıb.", PUB, now)
    _article(conn, 2, "https://apa.az/q2", "Badamdarda qaz olmayacaq",
             "Sabah saat 10:00-dan Səbail rayonunun Badamdar qəsəbəsində qaz olmayacaq.",
             PUB + timedelta(minutes=20), now)
    outages.run(conn, now)
    rows = conn.execute("SELECT * FROM outages WHERE service = 'qaz'").fetchall()
    assert len(rows) == 1
    assert rows[0]["settlement"] == "badamdar" and rows[0]["time_from"] == "10:00"
    assert conn.execute("SELECT COUNT(*) FROM outage_sources").fetchone()[0] == 2


def test_own_settlement_is_not_a_street():
    assert outages._only_place("Badamdar qəsəbəsi", "sabail", "badamdar")
    assert outages._only_place("Maştağa qəsəbələrinin bəzi ərazilərində", "sabuncu", "mastaga")
    assert not outages._only_place("Səngəçal", "qaradag", None)          # другой посёлок оставляем
    assert not outages._only_place("Bakıxanov küçəsi", "sabuncu", "bakixanov")
