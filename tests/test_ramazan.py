"""Календарь Рамазана: даты 2027, имсак/ифтар из расчёта намаза, страницы городов."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from gapp import config, namaz, ramazan


def test_dates_2027():
    days = ramazan.days(2027)
    assert days[0] == date(2027, 2, 8) and days[-1] == date(2027, 3, 8) and len(days) == 29
    assert ramazan.YEARS[2027]["bayram"] == (date(2027, 3, 9), date(2027, 3, 10))   # решение Кабмина
    assert [ramazan.night_before(2027, n) for n in ramazan.QADR] == [date(2027, 2, 26), date(2027, 2, 28), date(2027, 3, 2)]
    assert ramazan.night_before(2027, 27) == date(2027, 3, 6)


def test_status():
    assert ramazan.status(date(2027, 1, 1)) == ("before", 38)
    assert ramazan.status(date(2027, 2, 8)) == ("during", 1)
    assert ramazan.status(date(2027, 3, 8)) == ("during", 29)
    assert ramazan.status(date(2027, 3, 10)) == ("bayram", 0)
    assert ramazan.status(date(2027, 3, 11)) == ("after", 0)


def test_times_follow_namaz():
    # day.az (по календарю QMİ), Баку, январь 2027: имсак за 5 минут до субха.
    assert namaz.hhmm(ramazan.day_times("baki", date(2027, 1, 1))["imsak"]) == "06:32"
    assert namaz.hhmm(ramazan.day_times("baki", date(2027, 1, 31))["imsak"]) == "06:23"
    for slug, *_ in namaz.CITIES:
        for d in ramazan.days():
            t = ramazan.day_times(slug, d)
            assert t["imsak"] < t["fajr"] and t["sunset"] < t["iftar"]


def test_days_word():
    assert [ramazan.days_word(n, "ru") for n in (1, 3, 11, 22, 38)] == ["1 день", "3 дня", "11 дней", "22 дня", "38 дней"]


@pytest.fixture()
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    from gapp.web import app
    return TestClient(app)


def test_pages(web):
    ru = web.get("/ramazan")
    assert ru.status_code == 200 and "Календарь Рамазана 2027 в Баку" in ru.text
    assert "8 февраля" in ru.text and "9–10 марта" in ru.text and '"FAQPage"' in ru.text
    assert ru.text.count("<tr") >= 29 + 4 and 'href="/ramazan/gence"' in ru.text and 'href="/namaz"' in ru.text
    assert "Календарь Рамазана в Гяндже" not in ru.text       # заголовок только своего города
    assert "Календарь Рамазана 2027 в Гяндже" in web.get("/ramazan/gence").text
    az = web.get("/az/ramazan/seki").text
    assert "Şəki Ramazan təqvimi 2027" in az and "İftar (məğrib)" in az and "8 fevral" in az
    moved = web.get("/ramazan/baki", follow_redirects=False)
    assert moved.status_code == 301 and moved.headers["location"] == "/ramazan"
    assert web.get("/ramazan/nowhere").status_code == 404
    sitemap = web.get("/sitemap.xml").text
    assert "/ramazan</loc>" in sitemap and "/az/ramazan/gence</loc>" in sitemap
    assert 'href="/ramazan"' in web.get("/namaz").text and 'href="/az/ramazan"' in web.get("/az/namaz-vaxti").text
