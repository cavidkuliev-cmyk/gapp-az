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


def test_fetch_proxy_only_for_listed_site(monkeypatch):
    """GAPP_FETCH_PROXY: oxu.az и его поддомены идут через другой сервер, остальные напрямую."""
    from gapp import netclient
    proxies = config.FETCH_PROXIES.__class__()
    proxies["oxu.az"] = "http://10.0.0.5:8888"
    mounts = netclient.proxy_mounts(proxies)
    assert set(mounts) == {"all://oxu.az", "all://*.oxu.az"}
    client = netclient.make_client(proxies=proxies)
    assert client.headers["User-Agent"] == config.USER_AGENT  # бот не маскируется
    url = __import__("httpx").URL
    oxu = client._transport_for_url(url("https://oxu.az/ru/x"))
    assert client._transport_for_url(url("https://images.oxu.az/x.jpg")) is oxu
    assert client._transport_for_url(url("https://report.az/x")) is not oxu
    assert netclient.proxy_mounts({}) == {}


def test_fetch_proxy_setting_parsed(monkeypatch):
    import importlib
    monkeypatch.setenv("GAPP_FETCH_PROXY", " Oxu.az = http://1.2.3.4:8888 , bad, ")
    try:
        assert importlib.reload(config).FETCH_PROXIES == {"oxu.az": "http://1.2.3.4:8888"}
    finally:
        monkeypatch.delenv("GAPP_FETCH_PROXY")
        importlib.reload(config)


def test_instagram_reel_in_article_is_embedded():
    """Новости Oxu.az с пометкой «Видео» встраивают ролик Instagram блоком blockquote."""
    from gapp import scrape, web
    html = (f"<html><body><article><p>{PARA}</p><blockquote class='instagram-media' "
            "data-instgrm-permalink='https://www.instagram.com/reel/DhTb7v4An-_/?utm_source=ig_embed'>"
            "<a href='https://www.instagram.com/reel/DhTb7v4An-_/'>Посмотреть эту публикацию в Instagram</a>"
            f"</blockquote><p>{PARA} Два.</p><p>{PARA} Три.</p></article></body></html>")
    text, media = scrape.article_content(html, ARTICLE)
    assert {"type": "video", "url": "https://www.instagram.com/reel/DhTb7v4An-_/?utm_source=ig_embed"} in media
    item = web.media_item(media[-1])
    assert item == {"kind": "embed", "url": "https://www.instagram.com/reel/DhTb7v4An-_/embed/", "tall": True}
    assert web.social_embed("https://www.tiktok.com/@news.az/video/7300000000000000000") == \
        "https://www.tiktok.com/embed/v2/7300000000000000000"
    assert web.social_embed("https://www.instagram.com/oxu.az/") is None


def test_bot_page_lists_user_agent_and_ips(tmp_path, monkeypatch):
    """gapp.az/bot: по ней сайты и Cloudflare (Verified Bots) проверяют, что запрос от GappBot."""
    from fastapi.testclient import TestClient
    from gapp import db
    from gapp.web import app
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.connect().close()
    monkeypatch.setattr(config, "BOT_IPS", ["5.222.15.10", "2a01:4f9::1"])
    client = TestClient(app)
    page = client.get("/bot")
    assert page.status_code == 200
    assert config.USER_AGENT in page.text and "5.222.15.10" in page.text and "robots.txt" in page.text
    for url in ("/bot/ips.txt", "/bot/ips.json"):
        resp = client.get(url)
        assert resp.headers["content-type"].startswith("application/json")
        assert resp.json()["prefixes"] == [{"ipv4Prefix": "5.222.15.10/32"}, {"ipv6Prefix": "2a01:4f9::1/128"}]
