"""Полный текст статей: из ленты, со страницы, с уважением к запретам сайтов."""
from datetime import datetime, timezone
from email.utils import format_datetime

import httpx
import pytest

from gapp import collector, config, db, scrape

PARA = "Это абзац текста статьи, достаточно длинный, чтобы считаться настоящим содержанием новости. "
NOW = format_datetime(datetime.now(timezone.utc))


def page(title: str) -> str:
    return f"""<html lang="ru"><head><title>{title}</title></head><body>
<header><p>Меню сайта</p></header><div class="side"><p>Реклама</p></div>
<article><h1>{title}</h1><div><p>{PARA}<b>Важное</b> слово.</p><figure><p>Подпись к фото</p></figure>
<p>{PARA}</p><p>{PARA}</p></div></article>
<footer><p>{PARA * 6}</p></footer><script>var x = "<p>код</p>";</script></body></html>"""


def rss(items: str) -> bytes:
    return (f"<?xml version='1.0' encoding='UTF-8'?><rss version='2.0' "
            f"xmlns:content='http://purl.org/rss/1.0/modules/content/'><channel><title>T</title>"
            f"{items}</channel></rss>").encode()


def item(n: int, title: str, extra: str = "") -> str:
    return (f"<item><title>{title}</title><link>https://s.az/news/{n}</link>"
            f"<description>Короткий анонс новости номер {n}.</description>"
            f"<pubDate>{NOW}</pubDate>{extra}</item>")


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(collector.time, "sleep", lambda s: None)
    c = db.connect()
    c.execute("INSERT INTO sources(id, name, site) VALUES(1, 'Сайт', 'https://s.az')")
    c.execute("INSERT INTO feeds(source_id, url) VALUES(1, 'https://s.az/rss')")
    c.commit()
    yield c
    c.close()


def client_for(routes, hits):
    def handler(request):
        url = str(request.url)
        hits.append(url)
        if url not in routes:
            return httpx.Response(404)
        value = routes[url]
        if isinstance(value, int):
            return httpx.Response(value)
        return httpx.Response(200, content=value if isinstance(value, bytes) else value.encode())
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_article_body_picks_the_article_block():
    body = scrape.article_body(page("Заголовок"))
    assert body.count("\n") == 2 and "Важное слово." in body
    for junk in ("Меню", "Реклама", "Подпись", "код"):
        assert junk not in body
    assert scrape.article_body("<html><body><p>Мало текста</p></body></html>") == ""
    ld = ('<script type="application/ld+json">{"@type": "NewsArticle", "articleBody": "'
          + PARA * 3 + '\\n\\nВторой абзац."}</script><p>мусор</p>')
    assert scrape.article_body(ld).split("\n")[-1] == "Второй абзац."


def test_body_from_feed_needs_no_page_fetch(conn):
    full = f"<content:encoded><![CDATA[<p>{PARA}</p><p>{PARA}{PARA}</p>]]></content:encoded>"
    hits = []
    client = client_for({"https://s.az/rss": rss(item(1, "В Баку открыли новую станцию метро", full))}, hits)
    stats = collector.collect_once(conn, client)
    assert stats["new"] == 1 and stats["body_saved"] == 0
    row = conn.execute("SELECT body, body_status FROM articles").fetchone()
    assert row["body_status"] == "feed" and row["body"].count("\n") == 1
    assert not any("/news/" in h for h in hits)


def test_body_fetched_from_page_once_with_limits(conn, monkeypatch):
    monkeypatch.setattr(config, "BODY_FETCH_PER_SITE", 2)
    titles = ["В Баку открыли новую станцию метро", "Центробанк объявил курс маната на завтра",
              "Сборная назвала состав на отборочный матч"]
    routes = {"https://s.az/rss": rss("".join(item(n, t) for n, t in enumerate(titles, 1)))}
    routes.update({f"https://s.az/news/{n}": page(t) for n, t in enumerate(titles, 1)})
    hits = []
    client = client_for(routes, hits)
    assert collector.collect_once(conn, client)["body_saved"] == 2      # лимит на сайт за обход
    assert collector.collect_once(conn, client)["body_saved"] == 1      # остаток добран
    assert collector.collect_once(conn, client)["body_saved"] == 0
    assert sum("/news/" in h for h in hits) == 3                         # каждая страница один раз
    rows = conn.execute("SELECT body, body_status FROM articles").fetchall()
    assert all(r["body_status"] == "page" and "Важное слово." in r["body"] for r in rows)


def test_blocked_sites_are_not_retried(conn):
    routes = {
        "https://s.az/rss": rss(item(1, "В Баку открыли новую станцию метро")
                                + item(2, "Центробанк объявил курс маната на завтра")),
        "https://s.az/news/1": 403, "https://s.az/news/2": 403,
    }
    hits = []
    client = client_for(routes, hits)
    collector.collect_once(conn, client)
    collector.collect_once(conn, client)
    assert sum("/news/" in h for h in hits) == 1  # после первого отказа сайт больше не трогаем
    assert {r[0] for r in conn.execute("SELECT body_status FROM articles")} == {"blocked"}


def test_robots_disallow_stops_body_fetch(conn):
    routes = {
        "https://s.az/rss": rss(item(1, "В Баку открыли новую станцию метро")),
        "https://s.az/robots.txt": "User-agent: *\nDisallow: /news/\n",
        "https://s.az/news/1": page("x"),
    }
    hits = []
    collector.collect_once(conn, client_for(routes, hits))
    assert not any("/news/" in h for h in hits)
    assert conn.execute("SELECT body_status FROM articles").fetchone()[0] == "blocked"


MEDIA_PAGE = f"""<html><head><meta property="og:image" content="https://s.az/img/main.jpg">
<script type="application/ld+json">{{"@type": "NewsArticle", "headline": "h",
"video": {{"@type": "VideoObject", "embedUrl": "https://www.youtube.com/embed/abc123"}}}}</script></head><body>
<header><img src="/img/logo.png"><img src="/img/menu-photo.jpg"></header>
<main><article><h1>Заголовок</h1>
<figure><img src="/img/main.jpg" alt=""><figcaption>Подпись</figcaption></figure>
<div class="text"><p>{PARA}</p>
<div class="gallery"><img data-src="/img/second.jpg" src="data:image/gif;base64,R0lGOD"><img src="/img/icon-share.png"></div>
<p>{PARA}</p><iframe src="https://www.youtube.com/embed/abc123"></iframe>
<iframe src="https://ads.example.com/frame"></iframe>
<video poster="/img/poster.jpg"><source src="/video/clip.mp4" type="video/mp4"></video><p>{PARA}</p></div>
<aside><img src="/img/related.jpg"></aside></article></main>
<footer><img src="/img/footer-photo.jpg"></footer></body></html>"""


def test_article_media_links():
    body, media = scrape.article_content(MEDIA_PAGE, "https://s.az/news/1")
    assert body.count("\n") == 2
    assert media == [
        {"type": "image", "url": "https://s.az/img/main.jpg"},
        {"type": "video", "url": "https://www.youtube.com/embed/abc123"},
        {"type": "image", "url": "https://s.az/img/second.jpg"},
        {"type": "image", "url": "https://s.az/img/poster.jpg"},
        {"type": "video", "url": "https://s.az/video/clip.mp4"},
    ]


def test_media_saved_from_page_and_feed(conn):
    import json

    full = (f"<content:encoded><![CDATA[<p>{PARA}</p><img src='https://s.az/img/in-feed.jpg'>"
            f"<p>{PARA}{PARA}</p><iframe src='https://www.youtube.com/embed/zzz'></iframe>]]></content:encoded>"
            "<enclosure url='https://s.az/img/cover.jpg' length='0' type='image/jpeg'/>")
    routes = {
        "https://s.az/rss": rss(item(1, "В Баку открыли новую станцию метро", full)
                                + item(2, "Центробанк объявил курс маната на завтра")),
        "https://s.az/news/2": MEDIA_PAGE,
    }
    hits = []
    collector.collect_once(conn, client_for(routes, hits))
    rows = {r["url"]: r for r in conn.execute("SELECT url, body_status, media FROM articles")}
    feed_media = json.loads(rows["https://s.az/news/1"]["media"])
    assert rows["https://s.az/news/1"]["body_status"] == "feed"
    assert [m["url"] for m in feed_media] == [
        "https://s.az/img/cover.jpg", "https://s.az/img/in-feed.jpg", "https://www.youtube.com/embed/zzz"]
    page_media = json.loads(rows["https://s.az/news/2"]["media"])
    assert rows["https://s.az/news/2"]["body_status"] == "page" and len(page_media) == 5
    assert not any(h.endswith((".jpg", ".mp4")) for h in hits)  # сами файлы не скачиваются


def _story_page(conn, source_extra=""):
    from fastapi.testclient import TestClient

    from gapp.web import app

    full = (f"<content:encoded><![CDATA[<p>{PARA}</p><img src='https://s.az/img/a.jpg'>"
            f"<p>Хвост <b>статьи</b>. {PARA}</p><p>{PARA}</p><img src='https://s.az/img/b.jpg'>"
            "<iframe src='https://www.youtube.com/embed/zzz'></iframe>"
            "<iframe src='https://evil.example/x'></iframe>]]></content:encoded>")
    collector.collect_once(conn, client_for(
        {"https://s.az/rss": rss(item(1, "В Баку открыли <станцию> метро", full))}, []))
    story = conn.execute("SELECT id, slug FROM stories").fetchone()
    return TestClient(app).get(f"/novost/{story['slug']}-{story['id']}")


def test_story_page_shows_full_text_photo_and_video(conn):
    page = _story_page(conn).text
    assert "Хвост статьи." in page and "<p>Короткий анонс" not in page
    assert 'src="https://s.az/img/a.jpg"' in page and 'src="https://s.az/img/b.jpg"' in page
    assert 'src="https://www.youtube.com/embed/zzz"' in page
    # Без адреса страницы YouTube показывает «Ошибка 153»: плееру нужен Referer.
    assert 'referrerpolicy="strict-origin-when-cross-origin"' in page
    assert "evil.example" not in page                       # посторонние вставки не показываются
    assert "Источник: <b>Сайт</b>" in page and 'href="https://s.az/news/1"' in page
    assert "<станцию>" not in page                         # разметка из заголовков не попадает на страницу


def test_full_text_can_be_switched_off(conn, monkeypatch):
    conn.execute("UPDATE sources SET show_text = 0")
    conn.commit()
    page = _story_page(conn).text                           # выключено для источника
    assert "Хвост статьи." not in page and "<p>Короткий анонс" in page


def test_full_text_global_switch(conn, monkeypatch):
    monkeypatch.setattr(config, "SHOW_FULL_TEXT", False)
    page = _story_page(conn).text
    assert "Хвост статьи." not in page and "<p>Короткий анонс" in page


def test_body_stats_prints_sizes(conn, capsys):
    from gapp import body_stats

    full = f"<content:encoded><![CDATA[<p>{PARA}</p><p>{PARA}{PARA}</p>]]></content:encoded>"
    collector.collect_once(conn, client_for({"https://s.az/rss": rss(item(1, "В Баку открыли метро", full))}, []))
    body_stats.main()
    out = capsys.readouterr().out
    assert "Место в базе по дням" in out and "Файл базы:" in out and "Сайт" in out


RELATED_PAGE = f"""<html><body><div class="wrap"><div class="content"><h1>Заголовок</h1>
<img src="/img/photo1.jpg"><p>{PARA}</p><p>{PARA}</p><p>{PARA}</p><p>{PARA}</p><img src="/img/photo2.jpg"></div>
<div class="related-news"><div><img src="/img/other1.jpg"></div></div>
<ul><li><a href="/news/77"><img src="/img/card1.jpg"></a></li></ul>
<a href="/img/big.jpg"><img src="/img/photo3.jpg"></a></div></body></html>"""


def test_related_cards_are_not_article_media():
    _, media = scrape.article_content(RELATED_PAGE, "https://s.az/news/1")
    assert [m["url"] for m in media] == [
        "https://s.az/img/photo1.jpg", "https://s.az/img/photo2.jpg", "https://s.az/img/photo3.jpg"]


def test_share_buttons_and_ads_are_not_media():
    page = f"""<html><body><div><img src="/media/qaz.png"><p>{PARA}</p><p>{PARA}</p><p>{PARA}</p><p>{PARA}</p>
<img src="/images/share_btn_wa.png"><img src="/images/share_btn_print.png"><img src="/adv/Azernews-Reklam.png"></div></body></html>"""
    _, media = scrape.article_content(page, "https://s.az/news/1")
    assert [m["url"] for m in media] == ["https://s.az/media/qaz.png"]
    from gapp import web
    old = [{"type": "image", "url": "https://s.az/media/qaz.png"},
           {"type": "image", "url": "https://s.az/images/share_btn_tg.png"}]
    assert [b["kind"] for b in web.full_blocks("a\nb", old)].count("image") == 1


def test_story_shows_article_with_most_photos(conn):
    import json as _json

    from fastapi.testclient import TestClient

    from gapp.web import app

    page = _story_page(conn)  # статья-источник с двумя фото и видео
    story = conn.execute("SELECT id, slug FROM stories").fetchone()
    conn.execute("INSERT INTO sources(id, name, site) VALUES(9, 'Богатый', 'https://r.az')")
    gallery = [{"type": "image", "url": f"https://r.az/g{n}.jpg"} for n in range(6)]
    conn.execute(
        "INSERT INTO articles(source_id, story_id, url, title, summary, published_at, fetched_at, title_hash, body, "
        "body_status, media, tokens, rubric) VALUES(9, ?, 'https://r.az/1', 'В Баку открыли станцию', '', "
        "'2026-11-23T10:00:00Z', '2026-11-23T10:00:00Z', 'h9', ?, 'page', ?, '', 'obshestvo')",
        (story["id"], PARA * 3, _json.dumps(gallery)))
    conn.commit()
    html = TestClient(app).get(f"/novost/{story['slug']}-{story['id']}").text
    assert "https://r.az/g5.jpg" in html and "https://s.az/img/a.jpg" not in html


def test_dedupe_same_photo_in_two_sizes():
    from gapp import scrape
    items = [
        {"type": "image", "url": "https://lent.az/storage/news/2026/n/29/resize/abc123.jpg"},
        {"type": "image", "url": "https://lent.az/storage/news/2026/n/29/big/abc123.webp"},
        {"type": "image", "url": "https://x.az/up/photo-300x200.jpg"},
        {"type": "image", "url": "https://x.az/up/photo.jpg"},
        {"type": "image", "url": "https://x.az/up/other.jpg"},
        {"type": "video", "url": "https://www.youtube.com/embed/aaaaaaaaaaa"},
    ]
    urls = [m["url"] for m in scrape.dedupe_images(items)]
    assert urls == ["https://lent.az/storage/news/2026/n/29/big/abc123.webp", "https://x.az/up/photo-300x200.jpg",
                    "https://x.az/up/other.jpg", "https://www.youtube.com/embed/aaaaaaaaaaa"]


SHORT = "Короткая новость Trend о встрече, абзац статьи средней длины для проверки разбора. "
FEED_CARD = ('<p><a href="/politics/{n}.html">Заголовок другой новости из ленты сайта номер {n}, '
             'довольно длинный, чтобы перевесить текст статьи</a></p>')
TREND_PAGE = ("<html><head><meta property='og:title' content='Встреча'>"
              "<meta property='og:image' content='https://ru.trend.az/media/main.jpg'></head><body>"
              "<div class='page'><div class='article'><h1>Встреча</h1>"
              + "".join(f"<p>{SHORT}</p>" for _ in range(4))
              + "<img src='https://ru.trend.az/media/photo2.jpg'>"
              "<iframe src='https://newstube.az/embed/204226'></iframe></div>"
              "<div class='newsfeed'>" + "".join(FEED_CARD.format(n=n) for n in range(40))
              + "</div></div></body></html>")


def test_short_article_wins_over_longer_news_feed():
    # Лента других новостей длиннее статьи, но это ссылки: брать надо текст статьи.
    body, media = scrape.article_content(TREND_PAGE, "https://ru.trend.az/a/1.html")
    assert body.count("\n") == 3 and "Заголовок другой новости" not in body
    urls = [m["url"] for m in media]
    assert "https://ru.trend.az/media/photo2.jpg" in urls
    assert "https://newstube.az/embed/204226" in urls


def test_temporary_errors_are_retried_then_given_up(conn):
    routes = {"https://s.az/rss": rss(item(1, "В Баку открыли новую станцию метро")),
              "https://s.az/news/1": 503}
    hits = []
    client = client_for(routes, hits)
    for _ in range(4):
        collector.collect_once(conn, client)
    assert sum("/news/" in h for h in hits) == collector.BODY_TRIES
    assert conn.execute("SELECT body_status FROM articles").fetchone()[0] == "failed"


def test_lead_and_photo_from_page_when_text_fails(conn):
    lead = ("<html><head><meta property='og:description' content='Анонс статьи со страницы издания.'>"
            "<meta property='og:image' content='https://s.az/img/lead.jpg'></head>"
            "<body><p>Мало текста</p></body></html>")
    routes = {"https://s.az/rss": rss("<item><title>В Баку открыли новую станцию метро</title>"
                                      "<link>https://s.az/news/1</link>"
                                      f"<pubDate>{NOW}</pubDate></item>"),
              "https://s.az/news/1": lead}
    collector.collect_once(conn, client_for(routes, []))
    story = conn.execute("SELECT summary, image FROM stories").fetchone()
    assert story["image"] == "https://s.az/img/lead.jpg"
    assert "Анонс статьи" in story["summary"]


def test_source_audit_table(conn, capsys):
    from gapp import source_audit
    routes = {"https://s.az/rss": rss(item(1, "В Баку открыли новую станцию метро")),
              "https://s.az/news/1": page("x")}
    collector.collect_once(conn, client_for(routes, []))
    source_audit.main([])
    out = capsys.readouterr().out
    assert "Сайт" in out and "100%" in out


AZ_LINE = "Ceyhun Bayramov ABŞ dövlət katibinin köməkçisi ilə ikitərəfli münasibətləri müzakirə edib. "
NO_P_PAGE = ("<html><head><meta property='og:title' content='Bayramov'></head><body>"
             "<nav><a href='/'>Əsas</a><a href='/siyaset'>Siyasət</a></nav>"
             "<div class='wrap'><div class='news-text'><h1>Bayramov</h1>"
             "<img src='https://azxeber.com/photo/1.jpg'>"
             + "<br><br>".join(AZ_LINE * 2 for _ in range(4))
             + "</div><div class='list'>" + "".join(
                 f"<div><a href='/x/{n}'>Başqa xəbərin uzun başlığı nömrə {n} burada</a></div>" for n in range(30))
             + "</div><p>Müəllif hüquqları qorunur</p></div></body></html>")


def test_article_without_p_tags_uses_text_lines():
    # Azxeber: текст статьи строками через <br>, без абзацев <p>.
    body, media = scrape.article_content(NO_P_PAGE, "https://azxeber.com/az/x")
    assert body.count("\n") == 3 and "Başqa xəbərin" not in body
    assert "Əsas" not in body
    assert media and media[0]["url"] == "https://azxeber.com/photo/1.jpg"


def test_first_photo_loads_at_once_with_title_as_alt(conn):
    page = _story_page(conn).text
    assert '<img src="https://s.az/img/a.jpg" alt="В Баку открыли метро" fetchpriority="high"' in page
    assert '<img src="https://s.az/img/b.jpg" alt="" loading="lazy"' in page


def test_photo_that_fails_to_load_is_removed(conn):
    # Битая ссылка у издателя: вместо значка битой картинки и alt-текста фото убирается.
    page = _story_page(conn).text
    assert page.count('onerror="this.remove()"') == 2


def test_other_news_cards_without_links_on_photos_are_dropped():
    # Axar.az: после статьи «Digər xəbərlər», фото без ссылки, под ним заголовок-ссылка.
    cards = "".join(
        f'<div class="nw"><img src="/media/other{n}.jpg"><h1><a href="/news/gundem/{n}.html">'
        f"Başqa xəbər nömrə {n}</a></h1></div>" for n in range(4))
    page = f"""<html><body><div class="content"><img src="/media/main.jpg">
<p>{PARA}</p><p>{PARA}</p><img src="/media/inside.jpg"><p>Foto: arxiv</p><p>{PARA}</p>
<h3>Digər xəbərlər</h3>{cards}<img src="/media/late.jpg"></div></body></html>"""
    _, media = scrape.article_content(page, "https://axar.az/news/planet/1.html")
    assert [m["url"] for m in media] == [
        "https://axar.az/media/main.jpg", "https://axar.az/media/inside.jpg"]


def test_photo_under_linked_heading_is_a_card_even_without_block_title():
    page = f"""<html><body><article><img src="/media/main.jpg"><p>{PARA}</p><p>{PARA}</p>
<img src="/media/card.jpg"><h2><a href="/news/2.html">Читайте: другая новость дня</a></h2>
<p>{PARA}</p></article></body></html>"""
    _, media = scrape.article_content(page, "https://s.az/news/1")
    assert [m["url"] for m in media] == ["https://s.az/media/main.jpg"]


@pytest.mark.parametrize("url, expected", [
    ("https://www.youtube.com/embed/abcdefghijk?rel=0", "https://www.youtube.com/embed/abcdefghijk"),
    ("http://youtube.com/embed/abcdefghijk", "https://www.youtube.com/embed/abcdefghijk"),
    ("https://youtu.be/abcdefghijk?t=30", "https://www.youtube.com/embed/abcdefghijk?start=30"),
    ("https://m.youtube.com/watch?feature=share&v=abcdefghijk", "https://www.youtube.com/embed/abcdefghijk"),
    ("https://www.youtube.com/shorts/abcdefghijk", "https://www.youtube.com/embed/abcdefghijk"),
])
def test_youtube_links_become_embedded_players(url, expected):
    from gapp.web import media_item
    assert media_item({"type": "video", "url": url}) == {"kind": "embed", "url": expected}


def test_non_video_youtube_links_stay_links():
    from gapp.web import media_item
    assert media_item({"type": "video", "url": "https://www.youtube.com/channel/UCabc"})["kind"] == "link"


def test_list_items_kept_in_article_text():
    # Trend: «Самые кассовые фильмы»: названия в <ol><li>, без <p>. Раньше пропадали.
    html = f"""<html><head><title>Кассовые фильмы</title></head><body>
    <nav><ul><li><a href="/">Главная</a></li><li><a href="/life">Жизнь</a></li></ul></nav>
    <div class="article"><p>{PARA}</p><p><strong>Зарубежные фильмы</strong></p>
    <ol><li>"Человек-паук: Новый день" – режиссёр Дестин Дэниел Креттон.</li>
    <li><p>"Одиссея" – режиссёр Кристофер Нолан.</p></li></ol>
    <ul><li>Мультфильмы тоже в списке</li><li></li></ul>
    <ul><li><a href="/news/1">Другая новость со ссылкой на соседнюю статью</a></li></ul>
    <p>{PARA}</p></div></body></html>"""
    text = scrape.article_body(html).split("\n")
    assert '1. "Человек-паук: Новый день" – режиссёр Дестин Дэниел Креттон.' in text
    assert '2. "Одиссея" – режиссёр Кристофер Нолан.' in text
    assert "• Мультфильмы тоже в списке" in text
    assert not any("Главная" in p or "Другая новость" in p or p.strip() in ("•", "1.") for p in text)
    assert text.index("Зарубежные фильмы") < text.index('2. "Одиссея" – режиссёр Кристофер Нолан.')


def test_text_split_into_sibling_blocks_is_joined():
    # Haqqin.az: текст статьи в нескольких <div class="block-text">, между ними фото.
    html = f"""<html><head><title>Тарифы</title></head><body><div class="article-block">
<div class="block-text"><p>Начало: бензин. {PARA}</p></div>
<div class="block-photo"><img src="https://site.az/1.jpg"></div>
<div class="block-text"><p>Середина: вода. {PARA}</p><p>{PARA}</p><p>{PARA}</p></div>
<div class="block-photo"><img src="https://site.az/2.jpg"></div>
<div class="block-text"><p>Конец: транспорт. {PARA}</p></div>
</div><aside><div class="block-text"><p>Другие новости: {PARA}</p></div></aside></body></html>"""
    text, media = scrape.article_content(html, "https://site.az/news/1")
    paras = text.split("\n")
    assert paras[0].startswith("Начало: бензин.")
    assert paras[-1].startswith("Конец: транспорт.")
    assert len(paras) == 5
    assert [m["url"] for m in media] == ["https://site.az/1.jpg", "https://site.az/2.jpg"]
