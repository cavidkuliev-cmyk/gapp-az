"""Страницы раздела отключений (az и ru), sitemap и блок на странице новости."""
from datetime import datetime, time, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from gapp import config, db, kesinti, outages
from gapp.collector import ingest
from gapp.web import app

NOW = datetime.now(timezone.utc)
TODAY = kesinti.today(NOW)

BODY = ("Bu gün Səbail rayonunun Badamdar qəsəbəsində İ.Ağayev küçəsində təmir işləri ilə əlaqədar saat "
        "09:00-dan 12:00-dək elektrik enerjisi verilməyəcək. Bu barədə \"Azərişıq\" ASC məlumat yayıb.\n"
        "Yasamal rayonunda Landau küçəsində saat 10:00-dan 14:00-dək işıq olmayacaq.")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    conn = db.connect()
    conn.execute("INSERT INTO sources(id, name, site, lang) VALUES(1, 'Report (az)', 'https://report.az', 'az')")
    conn.execute("INSERT INTO sources(id, name, site, lang, title) VALUES(2, 'APA (az)', 'https://apa.az', 'az', 'APA')")
    # «Bu gün» в тексте: новость должна выйти сегодня по Баку, и в первый час после полуночи тоже.
    pub = max(NOW - timedelta(minutes=50), datetime.combine(TODAY, time(), kesinti.TZ) + timedelta(seconds=1))
    for sid, url in ((1, "https://report.az/energetika/x"), (2, "https://apa.az/y")):
        ingest(conn, sid, {"title": "Bakının bəzi ərazilərində işıq olmayacaq", "url": url, "summary": "", "image": "",
                           "rubric": "raznoe", "published_at": pub, "body": BODY}, NOW)
    conn.commit()
    outages.run(conn, NOW)
    conn.close()
    return TestClient(app)


def test_section_home_and_today(client):
    for path in ("/az/kesinti", "/az/kesinti/bu-gun", "/otklyucheniya", "/otklyucheniya/segodnya"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "Badamdar" in r.text or "Бадамдар" in r.text
        assert "09:00–12:00" in r.text
        assert "report.az/energetika/x" in r.text
    r = client.get("/az/kesinti/bu-gun")
    assert "Bu gün (" in r.text and "Bakıda işıq, su və qaz olmayacaq ünvanlar" in r.text
    assert 'hreflang="ru" href="https://gapp.az/otklyucheniya/segodnya"' in r.text
    r = client.get("/otklyucheniya/segodnya")
    assert "посёлок Бадамдар, Сабаильский район" in r.text and "Объявлено: Азеришыг" in r.text


def test_empty_tomorrow(client):
    r = client.get("/az/kesinti/sabah")
    assert r.status_code == 200
    assert "planlı kəsinti hələ elan olunmayıb" in r.text
    assert 'content="index, follow"' in r.text


def test_service_district_settlement_day_and_one(client):
    assert "Landau" in client.get("/az/kesinti/isiq").text
    assert "Badamdar" not in client.get("/az/kesinti/qaz").text
    r = client.get("/otklyucheniya/baku/yasamal")
    assert r.status_code == 200 and "Landau" in r.text and "Badamdar" not in r.text
    assert 'content="index, follow"' in r.text
    assert 'noindex' in client.get("/otklyucheniya/baku/xazar").text          # без записей
    r = client.get("/az/kesinti/baki/sabail/badamdar")
    assert r.status_code == 200 and "İ.Ağayev" in r.text
    assert client.get("/az/kesinti/baki/yasamal/badamdar").status_code == 404     # посёлок другого района
    assert client.get(f"/az/kesinti/{TODAY.isoformat()}").status_code == 200
    assert "noindex" in client.get(f"/az/kesinti/{(TODAY - timedelta(days=20)).isoformat()}").text
    assert client.get("/az/kesinti/2026-13-40").status_code == 404
    slug = f"{TODAY.isoformat()}-badamdar-i-agayev-kucesi"
    r = client.get(f"/az/kesinti/isiq/{slug}")
    assert r.status_code == 200 and "Badamdar qəsəbəsi" in r.text and "apa.az/y" in r.text
    assert client.get(f"/otklyucheniya/svet/{slug}").status_code == 200
    assert client.get(f"/otklyucheniya/gaz/{slug}").status_code == 404
    assert client.get("/az/kesinti/nese").status_code == 404
    assert client.get("/az/kesinti/bu-gun/", follow_redirects=False).status_code == 301


def test_sitemap_and_story_box(client):
    xml = client.get("/sitemap.xml").text
    assert "https://gapp.az/az/kesinti/bu-gun</loc>" in xml
    assert "https://gapp.az/otklyucheniya/baku/sabail/badamdar</loc>" in xml
    assert "/otklyucheniya/baku/xazar<" not in xml
    conn = db.connect()
    story = conn.execute("SELECT * FROM stories").fetchone()
    conn.close()
    r = client.get(f"/az/xeber/{story['slug']}-{story['id']}")
    assert "kəsintilər bölməsində" in r.text and "/az/kesinti/isiq/" in r.text
