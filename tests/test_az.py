"""Азербайджанская версия: язык, склейка сюжетов, страницы /az."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from gapp import collector, config, db
from gapp.collector import entry_to_item, ingest
from gapp.textutil import detect_rubric, slugify, text_lang, title_tokens


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    c = db.connect()
    c.execute("INSERT INTO sources(id, name, site) VALUES(1, 'Источник', 'https://a.az')")
    c.execute("INSERT INTO sources(id, name, site, lang, title) "
              "VALUES(2, 'Mənbə 1 (az)', 'https://b.az', 'az', 'Mənbə 1')")
    c.execute("INSERT INTO sources(id, name, site, lang) VALUES(3, 'Mənbə 2', 'https://c.az', 'az')")
    c.commit()
    yield c
    c.close()


def item(title, url):
    return {
        "title": title, "url": url, "summary": "", "image": "", "rubric": "ekonomika",
        "published_at": datetime.now(timezone.utc) - timedelta(minutes=5),
    }


def test_text_lang():
    assert text_lang("В Баку открыли новую дорогу") == "ru"
    assert text_lang("Bakıda yeni yol açıldı") == "az"
    assert text_lang("New road opened in Baku") == ""
    assert text_lang("Bakıda в Баку şəhər открыли дорогу") == ""


def test_az_tokens_slug_rubric():
    assert title_tokens("İLHAM ƏLİYEV Şuşada çıxış edib") == {"ilham", "əliyev", "şuşada", "çıxış"}
    assert slugify("Mərkəzi Bank məzənnəni açıqladı") == "merkezi-bank-mezenneni-achiqladi"
    assert detect_rubric(["İdman"]) == "sport"
    assert detect_rubric([], "https://x.az/iqtisadiyyat/123") == "ekonomika"


def test_entry_filter_by_source_language():
    now = datetime.now(timezone.utc)
    az = {"title": "Bakıda yeni yol açıldı", "link": "https://b.az/1"}
    ru = {"title": "В Баку открыли новую дорогу", "link": "https://b.az/2"}
    assert entry_to_item(az, now, "az")["title"] == "Bakıda yeni yol açıldı"
    assert entry_to_item(ru, now, "az") is None
    assert entry_to_item(az, now) is None


def test_az_pages_are_separate_from_russian(conn):
    ingest(conn, 1, item("Центробанк Азербайджана объявил курс маната на завтра", "https://a.az/1"))
    assert ingest(conn, 2, item("Mərkəzi Bank sabah üçün manatın məzənnəsini açıqladı", "https://b.az/1")) == "new"
    assert ingest(conn, 3, item("Mərkəzi Bank manatın sabah üçün rəsmi məzənnəsini açıqladı", "https://c.az/1")) == "joined"
    conn.commit()
    from gapp.web import app

    client = TestClient(app)
    home = client.get("/az")
    assert home.status_code == 200 and '<html lang="az">' in home.text
    assert "Əsas xəbərlər" in home.text and "Mərkəzi Bank" in home.text
    assert "daha 1 mənbə" in home.text and "Mənbə 1" in home.text and "(az)" not in home.text
    assert "Центробанк" not in home.text and "Источник" not in home.text
    assert 'hreflang="ru"' in home.text and 'hreflang="az"' in home.text

    ru_home = client.get("/").text
    assert "Центробанк" in ru_home and "Mərkəzi" not in ru_home and "Mənbə" not in ru_home
    assert 'href="/az"' in ru_home  # переключатель языка

    story = conn.execute("SELECT id, slug FROM stories WHERE lang = 'az'").fetchone()
    path = f"/az/xeber/{story['slug']}-{story['id']}"
    page = client.get(path)
    assert page.status_code == 200 and "Bu barədə kim yazır" in page.text
    assert 'content="noindex, follow"' in page.text          # без «Qısaca» закрыт от индексации
    conn.execute("UPDATE stories SET recap = 'Gapp.az xülasəsi.' WHERE id = ?", (story["id"],))
    conn.commit()
    assert 'content="index, follow' in client.get(path).text
    moved = client.get(f"/novost/{story['slug']}-{story['id']}", follow_redirects=False)
    assert moved.status_code == 301 and moved.headers["location"] == path

    assert client.get("/az/rubrika/ekonomika").status_code == 200
    assert "Mərkəzi" in client.get("/az/axtar", params={"q": "manatın"}).text
    assert "Mərkəzi" not in client.get("/poisk", params={"q": "manatın"}).text
    assert client.get("/az/haqqinda").status_code == 200
    assert "Mərkəzi" in client.get("/az/rss.xml").text and "Mərkəzi" not in client.get("/rss.xml").text
    sitemap = client.get("/sitemap.xml").text
    assert path in sitemap and "/az/rubrika/sport" in sitemap
    assert "<news:language>az</news:language>" in client.get("/news-sitemap.xml").text


def test_sync_sources_reads_language(tmp_path):
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    db._migrate(conn)
    path = tmp_path / "s.yaml"
    path.write_text(
        "sources:\n  - {name: A, site: 'https://a.az', feeds: ['https://a.az/rss']}\n"
        "  - {name: A (az), title: A, lang: az, site: 'https://a.az/az', feeds: ['https://a.az/az/rss']}\n",
        encoding="utf-8",
    )
    collector.sync_sources(conn, path)
    rows = conn.execute("SELECT name, lang, title FROM sources ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("A", "ru", ""), ("A (az)", "az", "A")]


def test_source_pages(conn):
    ingest(conn, 1, item("Центробанк Азербайджана объявил курс маната на завтра", "https://a.az/1"))
    ingest(conn, 1, item("В Баку открыли новую станцию метро для пассажиров", "https://a.az/2"))
    ingest(conn, 2, item("Mərkəzi Bank sabah üçün manatın məzənnəsini açıqladı", "https://b.az/1"))
    conn.commit()
    from gapp.web import app

    client = TestClient(app)
    ru_home = client.get("/").text
    assert 'href="/istochnik/istochnik"' in ru_home
    az_home = client.get("/az").text
    assert 'href="/az/menbe/menbe-1"' in az_home

    page = client.get("/istochnik/istochnik")
    assert page.status_code == 200
    assert "Центробанк" in page.text and "станцию метро" in page.text and "Mərkəzi" not in page.text
    assert 'content="index, follow' in page.text

    az = client.get("/az/menbe/menbe-1")
    assert az.status_code == 200 and "Mərkəzi Bank" in az.text and "Центробанк" not in az.text

    assert client.get("/istochnik/menbe-1").status_code == 404
    assert client.get("/az/menbe/istochnik").status_code == 404
    assert client.get("/istochnik/net-takogo").status_code == 404

    sitemap = client.get("/sitemap.xml").text
    assert "/istochnik/istochnik" in sitemap and "/az/menbe/menbe-1" in sitemap


def test_legacy_urls_return_410(conn):
    from gapp import web
    client = TestClient(web.app)
    assert client.get("/stariy-slug-statyi/").status_code == 410
    assert client.get("/news/12345.html").status_code == 410
    assert client.get("/category/mir/").status_code == 410
    assert client.get("/novost/net-takoy-1").status_code == 404
    assert client.get("/neizvestno").status_code == 404


def test_icons_and_og_default(conn):
    from gapp import web
    client = TestClient(web.app)
    assert client.get("/static/og-default.png").status_code == 200
    assert client.get("/favicon.ico", follow_redirects=False).status_code == 301
    html = client.get("/").text
    assert 'property="og:image"' in html and "/static/og-default.png" in html
    assert 'name="twitter:card"' in html


def test_schema_logo(conn):
    from gapp import web
    html = TestClient(web.app).get("/").text
    assert '"@type": "Organization"' in html and "icon-512.png" in html


def test_main_news_pages(conn):
    from gapp import web
    now = datetime.now(timezone.utc)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        "INSERT INTO stories(lang, title, slug, rubric, first_at, last_at, source_count, main_source) "
        "VALUES('ru', 'Большая новость', 'bolshaya', 'obshestvo', ?, ?, 6, 'А')", (ts, ts))
    conn.commit()
    client = TestClient(web.app)
    html = client.get("/glavnoe").text
    assert "Большая новость" in html and "Горячее" in html
    assert client.get("/az/esas").status_code == 200
    assert "Большая новость" in client.get("/rubrika/obshestvo").text
    assert "/glavnoe" in client.get("/sitemap.xml").text


def test_trailing_slash_redirects_permanently(conn):
    from gapp import web
    client = TestClient(web.app)
    for path, target in (("/az/", "/az"), ("/glavnoe/", "/glavnoe"), ("/rubrika/politika/?page=2", "/rubrika/politika?page=2")):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 301 and response.headers["location"] == target
    assert client.get("/stariy-slug-statyi/", follow_redirects=False).status_code == 410


def test_expired_video_is_gone(conn):
    from gapp import web
    client = TestClient(web.app)
    assert client.get("/video/AAAAAAAAAAA").status_code == 410
    assert client.get("/video/short").status_code == 404
