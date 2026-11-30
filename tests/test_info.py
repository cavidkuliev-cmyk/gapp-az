"""Курс ЦБ и погода: разбор, обновление по расписанию, страницы."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from gapp import config, db, info

CBAR = """<?xml version="1.0" encoding="UTF-8"?>
<ValCurs Date="{d}" Name="x"><ValType Type="Xarici valyutalar">
<Valute Code="USD"><Nominal>1</Nominal><Name>1 ABŞ dolları</Name><Value>{usd}</Value></Valute>
<Valute Code="EUR"><Nominal>1</Nominal><Name>1 Avro</Name><Value>1.9800</Value></Valute>
<Valute Code="XAU"><Nominal>1</Nominal><Name>gold</Name><Value>7000</Value></Valute>
<Valute Code="TRY"><Nominal>10</Nominal><Name>10 lira</Name><Value>0.4000</Value></Valute>
</ValType></ValCurs>"""


def met():
    base = datetime(2026, 11, 30, 8, tzinfo=timezone.utc)
    series = [{"time": (base + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "data": {"instant": {"details": {"air_temperature": 10 + (h % 6), "wind_speed": 3.2,
                                                "relative_humidity": 71}},
                        "next_1_hours": {"summary": {"symbol_code": "lightrain_day"}},
                        "next_6_hours": {"summary": {"symbol_code": "cloudy"}}}} for h in range(0, 60, 1)]
    return {"properties": {"timeseries": series}}


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    info._cache.update(at=0.0, value=None)
    c = db.connect()
    yield c
    c.close()
    info._cache.update(at=0.0, value=None)


def client_for(calls):
    def handler(request):
        calls.append(str(request.url))
        assert "GappBot" in request.headers["user-agent"]
        if "cbar.az" in request.url.host:
            day = request.url.path.rsplit("/", 1)[-1]
            if day.startswith("30.11"):
                return httpx.Response(200, text=CBAR.format(d=day, usd="1.7000"))
            if day.startswith("29.11"):
                return httpx.Response(200, text=CBAR.format(d=day, usd="1.6900"))
            return httpx.Response(404)
        return httpx.Response(200, json=met())
    return httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": config.USER_AGENT})


def test_parse_rates_per_unit_and_filters():
    rates = info.parse_rates(CBAR.format(d="x", usd="1.7").encode())
    assert rates == {"USD": 1.7, "EUR": 1.98, "TRY": pytest.approx(0.04)}
    assert info.parse_rates(b"not xml") == {}


def test_condition_names():
    assert info.condition("lightrain_day", "ru") == "Дождь" and info.condition("heavysnowshowers_night", "az") == "Qar"
    assert info.condition("rainandthunder", "ru") == "Гроза" and info.condition("", "ru") == "Облачно"


def test_refresh_saves_and_respects_interval(conn):
    calls = []
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    assert info.refresh(conn, client_for(calls), now) == {"rates": 1, "weather": 1}
    saved = json.loads(conn.execute("SELECT value FROM meta WHERE key='info:rates'").fetchone()[0])
    assert saved["date"] == "2026-11-30" and saved["rates"]["USD"] == {"value": 1.7, "prev": 1.69}
    weather = json.loads(conn.execute("SELECT value FROM meta WHERE key='info:weather'").fetchone()[0])
    assert weather["temp"] is not None and len(weather["forecast"]) == 3
    before = len(calls)
    assert info.refresh(conn, client_for(calls), now + timedelta(minutes=10)) == {"rates": 0, "weather": 0}
    assert len(calls) == before
    assert info.refresh(conn, client_for(calls), now + timedelta(minutes=40))["weather"] == 1


def test_failure_keeps_old_data(conn):
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    info.refresh(conn, client_for([]), now)
    broken = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    assert info.refresh(conn, broken, now + timedelta(hours=4)) == {"rates": 0, "weather": 0}
    assert conn.execute("SELECT COUNT(*) FROM meta WHERE key='info:rates'").fetchone()[0] == 1


def test_pages_and_strip(conn):
    from gapp.web import app
    web = TestClient(app)
    empty = web.get("/kurs")
    assert empty.status_code == 200 and "Пока нет данных" in empty.text and 'class="strip"' not in empty.text
    info.refresh(conn, client_for([]), datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
    info._cache.update(at=0.0, value=None)
    page = web.get("/kurs").text
    assert "Доллар США" in page and "1.7000" in page and "▲ 0.0100" in page and "Погода в Баку" in page
    assert 'class="strip"' in web.get("/").text and "USD" in web.get("/az").text
    az = web.get("/az/kurs").text
    assert "ABŞ dolları" in az and 'href="/kurs"' in az
    assert "/kurs</loc>" in web.get("/sitemap.xml").text and "/az/kurs</loc>" in web.get("/sitemap.xml").text
