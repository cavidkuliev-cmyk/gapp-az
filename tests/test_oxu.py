"""Oxu.az: русская RSS застряла, новости берём из новостной карты сайта (02.12.2026)."""
from datetime import datetime, timedelta, timezone

import yaml

from gapp import collector, config, refetch_bodies

from test_body import PARA, client_for, conn  # noqa: F401  (фикстура conn)

WHEN = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
ARTICLE = "https://oxu.az/ru/ekonomika/socar-nachal-sotrudnichestvo-s-universitetom-foto"
SITEMAP = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"
        xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">
<url><loc>{ARTICLE}</loc><lastmod>{WHEN}</lastmod>
<news:news><news:publication><news:name>Oxu.Az</news:name><news:language>ru</news:language></news:publication>
<news:publication_date>{WHEN}</news:publication_date>
<news:title>SOCAR начал сотрудничество с университетом Джорджа Вашингтона</news:title></news:news>
<image:image><image:loc>https://images.oxu.az/2026/12/02/socar.jpg</image:loc></image:image></url>
</urlset>"""
PAGE = f"<html><body><article><p>{PARA}</p><p>{PARA} Два.</p><p>{PARA} Три.</p></article></body></html>"


def _oxu(conn):
    conn.execute("DELETE FROM feeds")
    conn.execute("UPDATE sources SET name='Oxu.az', site='https://oxu.az/ru'")
    conn.execute("INSERT INTO feeds(source_id, url, kind) VALUES(1, 'https://oxu.az/sitemap-news-ru.xml', 'sitemap')")
    conn.commit()


def test_sources_use_news_sitemaps():
    with open(config.SOURCES_PATH, encoding="utf-8") as fh:
        sources = {s["name"]: s for s in yaml.safe_load(fh)["sources"]}
    ru = sources["Oxu.az"]["feeds"]
    assert {"url": "https://oxu.az/sitemap-news-ru.xml", "type": "sitemap"} in ru
    assert "https://ru.oxu.az/feed" not in ru
    az = sources["Oxu.az (az)"]["feeds"]
    assert {"url": "https://oxu.az/sitemap-news-az.xml", "type": "sitemap"} in az


def test_sitemap_gives_list_without_article_requests(conn, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "FETCH_BODIES", False)
    _oxu(conn)
    hits = []
    collector.collect_once(conn, client_for({"https://oxu.az/sitemap-news-ru.xml": SITEMAP}, hits))
    row = conn.execute("SELECT title, url, image FROM articles").fetchone()
    assert row["title"].startswith("SOCAR начал")
    assert row["url"] == ARTICLE and row["image"].endswith("socar.jpg")
    assert ARTICLE not in hits


def test_blocked_text_comes_back_after_whitelist(conn):  # noqa: F811
    _oxu(conn)
    routes = {"https://oxu.az/sitemap-news-ru.xml": SITEMAP, ARTICLE: 403}
    collector.collect_once(conn, client_for(routes, []))
    assert conn.execute("SELECT body_status FROM articles").fetchone()[0] == "blocked"

    refetch_bodies.main(["--blocked", "oxu.az"])  # Oxu.az добавил нас в белый список
    assert conn.execute("SELECT body_status FROM articles").fetchone()[0] == ""
    routes[ARTICLE] = PAGE
    collector.collect_once(conn, client_for(routes, []))
    row = conn.execute("SELECT body, body_status FROM articles").fetchone()
    assert row["body_status"] == "page" and PARA in row["body"]


def test_refetch_blocked_touches_only_that_site(conn):  # noqa: F811
    _oxu(conn)
    collector.collect_once(conn, client_for({"https://oxu.az/sitemap-news-ru.xml": SITEMAP, ARTICLE: 403}, []))
    refetch_bodies.main(["--blocked", "apa.az"])
    assert conn.execute("SELECT body_status FROM articles").fetchone()[0] == "blocked"
