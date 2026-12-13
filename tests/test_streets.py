"""Справочник улиц из OpenStreetMap (без настоящих запросов) и сопоставление улиц из объявлений."""
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from gapp import config, db, outages, streets

RELATIONS = {"elements": [
    {"type": "relation", "id": 101, "tags": {"name": "Yasamal rayonu", "name:ru": "Ясамальский район",
                                             "admin_level": "6", "boundary": "administrative"}},
    {"type": "relation", "id": 102, "tags": {"name": "Səbail rayonu", "admin_level": "6"}},
    {"type": "relation", "id": 999, "tags": {"name": "Abşeron rayonu", "admin_level": "6"}},
]}
WAYS = {
    101: {"elements": [
        {"type": "way", "id": 1, "tags": {"highway": "residential", "name": "Şərifzadə küçəsi",
                                          "name:ru": "улица Шарифзаде"}},
        {"type": "way", "id": 2, "tags": {"highway": "residential", "name": "Şərifzadə küçəsi"}},
        {"type": "way", "id": 3, "tags": {"highway": "primary", "name": "Şamsi Mehdiyev küçəsi",
                                          "name:ru": "улица Шамси Мехтиева", "old_name:ru": "улица Мехтиева"}},
        {"type": "way", "id": 4, "tags": {"highway": "residential", "name": "Landau küçəsi",
                                          "name:ru": "улица Ландау"}},
        {"type": "way", "id": 5, "tags": {"highway": "residential", "name": "Hüseyn Cavid prospekti"}},
        {"type": "way", "id": 6, "tags": {"highway": "residential", "name": "Hüseyn Cavid küçəsi"}},
    ]},
    102: {"elements": [
        {"type": "way", "id": 7, "tags": {"highway": "residential", "name": "İqor Ağayev küçəsi"}},
        {"type": "way", "id": 8, "tags": {"highway": "residential", "name": "Badamdar şossesi"}},
    ]},
}


def handler(request: httpx.Request) -> httpx.Response:
    query = parse_qs(request.content.decode())["data"][0]
    if "boundary" in query:
        return httpx.Response(200, json=RELATIONS)
    rel = int(query.split("area(id:")[1].split(")")[0]) - 3600000000
    return httpx.Response(200, json=WAYS.get(rel, {"elements": []}))


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(streets.time, "sleep", lambda s: None)
    c = db.connect()
    client = httpx.Client(transport=httpx.MockTransport(handler))
    streets.fetch(c, client)
    yield c
    c.close()


def test_fetch(conn):
    rows = {r["name_az"]: r for r in conn.execute("SELECT * FROM streets")}
    assert len(rows) == 7                                        # одинаковые куски одной улицы склеены
    assert rows["Şərifzadə küçəsi"]["name_ru"] == "улица Шарифзаде"
    assert rows["Şərifzadə küçəsi"]["district"] == "yasamal"
    assert rows["İqor Ağayev küçəsi"]["district"] == "sabail"
    assert "мехтиева" in rows["Şamsi Mehdiyev küçəsi"]["words"]


@pytest.mark.parametrize("district, raw, expected", [
    ("yasamal", "Ş.Mehdiyev küçəsi", "Şamsi Mehdiyev küçəsi"),
    ("yasamal", "улица Ш.Мехтиева", "Şamsi Mehdiyev küçəsi"),
    ("yasamal", "Şərifzadə küçəsində", "Şərifzadə küçəsi"),
    ("yasamal", "H.Cavid prospekti", "Hüseyn Cavid prospekti"),         # тип улицы различает тёзок
    ("yasamal", "Landau", "Landau küçəsi"),
    ("sabail", "İ.Ağayev küçəsi", "İqor Ağayev küçəsi"),
    ("sabail", "Landau küçəsi", None),                                 # в другом районе её нет
    ("yasamal", "Uydurma küçəsi", None),
])
def test_match(conn, district, raw, expected):
    m = streets.match(conn, district, raw)
    assert (m["az"] if m else None) == expected


def test_resolve_fills_district(conn):
    district, matched = streets.resolve(conn, "", ["İ.Ağayev küçəsi", "Naməlum küçəsi"])
    assert district == "sabail"
    assert matched == [{"raw": "İ.Ağayev küçəsi", "az": "İqor Ağayev küçəsi", "ru": "İqor Ağayev küçəsi",
                        "slug": "iqor-agayev-kucesi"}, {"raw": "Naməlum küçəsi"}]


def test_outage_gets_matched_streets(conn):
    pub = datetime(2026, 12, 14, 5, 0, tzinfo=timezone.utc)
    conn.execute("INSERT INTO sources(id, name, site, lang) VALUES(1, 'Report (az)', 'https://report.az', 'az')")
    from gapp.collector import ingest
    ingest(conn, 1, {"title": "Yasamalın bəzi ərazilərində qaz olmayacaq", "url": "https://report.az/q",
                     "summary": "", "image": "", "rubric": "raznoe", "published_at": pub,
                     "body": "Bu gün saat 10:00-dan Yasamal rayonunun Ş.Mehdiyev küçəsi və Landau küçəsində "
                             "təmir işləri ilə əlaqədar qaz verilməyəcək. Bu barədə \"Azəriqaz\" İB məlumat yayıb."},
           pub)
    conn.commit()
    outages.run(conn, pub + timedelta(hours=1))
    row = conn.execute("SELECT * FROM outages").fetchone()
    assert row["slug"] == "2026-12-14-yasamal-samsi-mehdiyev-kucesi"
    assert [m.get("az") for m in json.loads(row["streets_matched"])] == ["Şamsi Mehdiyev küçəsi", "Landau küçəsi"]


def test_fetch_retries_and_resumes(conn, monkeypatch):
    calls = {"n": 0}

    def flaky(request):
        query = parse_qs(request.content.decode())["data"][0]
        if "area(id:3600000102)" in query:
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(200, text="<html>rate limited</html>")     # не JSON
        return handler(request)

    conn.execute("DELETE FROM streets WHERE district = 'sabail'")
    stats = streets.fetch(conn, httpx.Client(transport=httpx.MockTransport(flaky)))
    assert stats == {"sabail": 2}                       # Yasamal уже был загружен и пропущен
    assert calls["n"] == 2


def test_fetch_district_failure_does_not_stop_others(conn, monkeypatch):
    monkeypatch.setattr(streets, "PAUSES", ())

    def broken(request):
        query = parse_qs(request.content.decode())["data"][0]
        if "area(id:3600000101)" in query:
            return httpx.Response(504)
        return handler(request)

    stats = streets.fetch(conn, httpx.Client(transport=httpx.MockTransport(broken)), refresh=True)
    assert stats == {"_failed": 1, "sabail": 2}


def test_background_loads_one_missing_district(conn):
    now = datetime(2026, 12, 13, 22, 0, tzinfo=timezone.utc)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert streets.background(conn, now, client) == {}                  # объявлений нет, справочник не нужен
    conn.execute("INSERT INTO outages(service, kind, day, day_end, district, slug, created_at, updated_at) "
                 "VALUES('qaz', 'plan', '2026-12-14', '2026-12-14', 'sabail', 'x', '', '')")
    conn.execute("DELETE FROM streets WHERE district = 'sabail'")
    conn.execute("DELETE FROM meta")
    assert streets.background(conn, now, client) == {"streets_loaded": 2}
    conn.execute("DELETE FROM streets WHERE district = 'sabail'")
    assert streets.background(conn, now + timedelta(minutes=5), client) == {}     # ещё рано
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(502)))
    assert streets.background(conn, now + timedelta(minutes=25), down) == {}      # сбой не роняет сборщик
    assert streets.background(conn, now + timedelta(minutes=50), client) == {"streets_loaded": 2}
