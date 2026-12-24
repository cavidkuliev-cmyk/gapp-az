"""Время намаза: расчёт сверен с таблицей Баку (метод Джафари), страницы городов."""
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from gapp import config, namaz

# islam.az, Баку, декабрь 2026: субх, восход, зухр, аср, магриб, иша, полночь.
BAKU_DEC_2026 = """1 06:18 07:44 12:30 14:56 17:34 18:30 23:47
8 06:24 07:51 12:32 14:56 17:33 18:30 23:49
16 06:30 07:57 12:36 14:58 17:34 18:32 23:53
24 06:34 08:01 12:40 15:01 17:38 18:35 23:57
31 06:36 08:03 12:44 15:06 17:43 18:40 00:00"""


def test_matches_baku_table():
    for line in BAKU_DEC_2026.splitlines():
        day, *expected = line.split()
        got = namaz.city_times("baki", date(2026, 12, int(day)))
        assert [namaz.hhmm(got[k]) for k in namaz.PRAYERS] == expected, day


def test_order_all_year_all_cities():
    for slug, *_ in namaz.CITIES:
        for month in range(1, 13):
            t = namaz.city_times(slug, date(2027, month, 15))
            assert t["fajr"] < t["sunrise"] < t["dhuhr"] < t["asr"] < t["maghrib"] < t["isha"] < t["midnight"]


def test_next_prayer():
    now = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)          # 13:00 в Баку
    assert namaz.next_prayer("baki", now)[0] == "asr"
    late = datetime(2026, 12, 24, 20, 0, tzinfo=timezone.utc)        # полночь в Баку
    key, at = namaz.next_prayer("baki", late)
    assert key == "fajr" and at.date() == date(2026, 12, 25)


@pytest.fixture()
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    from gapp.web import app
    return TestClient(app)


def test_pages(web):
    ru = web.get("/namaz")
    assert ru.status_code == 200 and "Время намаза в Баку сегодня" in ru.text and "Магриб" in ru.text
    assert ru.text.count('class="on"') >= 1 and 'href="/namaz/gence"' in ru.text
    assert 'hreflang="az" href="https://gapp.az/az/namaz-vaxti"' in ru.text or "/az/namaz-vaxti" in ru.text
    gence = web.get("/namaz/gence").text
    assert "Время намаза в Гяндже" in gence and 'href="/namaz"' in gence
    az = web.get("/az/namaz-vaxti/seki").text
    assert "Şəki namaz vaxtı bu gün" in az and "Məğrib" in az
    moved = web.get("/namaz/baki", follow_redirects=False)
    assert moved.status_code == 301 and moved.headers["location"] == "/namaz"
    assert web.get("/namaz/nowhere").status_code == 404
    sitemap = web.get("/sitemap.xml").text
    assert "/namaz</loc>" in sitemap and "/az/namaz-vaxti/gence</loc>" in sitemap
    assert 'href="/namaz"' in web.get("/kurs").text
