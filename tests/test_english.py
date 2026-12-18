"""Короткие новости на английском (раздел /en) через Claude API, без настоящих запросов."""
from datetime import timedelta

import anthropic
from fastapi.testclient import TestClient

from gapp import config, english
from test_recap import NOW, add, api_error, conn, fake, story  # noqa: F401  (conn: фикстура)

REPLY = ("HEADLINE: President Aliyev receives Turkish delegation in Baku\n"
         "TEXT: President Ilham Aliyev met a Turkish government delegation in Baku on Monday. The sides discussed "
         "transport links and energy projects, and several cooperation documents were signed after the talks.")


def three(conn, base="Президент принял делегацию из Турции в Баку"):
    for n, tail in ((1, ""), (2, " сегодня"), (3, " днём")):
        add(conn, n, base + tail)


def test_big_story_gets_english_item_and_page(conn):
    three(conn)
    add(conn, 4, "В Гяндже прошёл фестиваль гранатов")
    add(conn, 5, "В Гяндже прошёл фестиваль гранатов сегодня")       # 2 издания: в раздел не идёт
    client = fake(reply=REPLY)
    assert english.run(conn, NOW, client) == {"en": 1, "en_skipped": 0}
    call = client.messages.calls[0]
    assert call["model"] == "claude-haiku-5-5" and "Издание 3" in call["messages"][0]["content"]
    assert "Already published in English: none" in call["messages"][0]["content"]
    row = conn.execute("SELECT * FROM en_news").fetchone()
    assert row["status"] == "ok" and row["slug"] == "president-aliyev-receives-turkish-delegation-in-baku"
    assert english.run(conn, NOW, client) == {"en": 0, "en_skipped": 0}   # второй раз не платим

    from gapp.web import app, en_path, story_path
    web = TestClient(app)
    home = web.get("/en").text
    assert "Azerbaijan news in English" in home and "President Aliyev receives" in home and '<html lang="en">' in home
    page = web.get(en_path(row))
    assert page.status_code == 200 and "Ilham Aliyev met" in page.text and "NewsArticle" in page.text
    assert story_path(story(conn, "делегацию")) in page.text and "https://s1.az/" in page.text
    assert web.get(f"/en/news/wrong-slug-{row['id']}", follow_redirects=False).status_code == 301
    assert web.get("/en/news/nothing-999").status_code == 404
    # Обратная ссылка со страницы сюжета, RSS и карты сайта.
    assert "In English:" in web.get(story_path(story(conn, "делегацию"))).text
    assert "President Aliyev receives" in web.get("/en/rss.xml").text
    assert en_path(row) in web.get("/sitemap.xml").text
    assert "<news:language>en</news:language>" in web.get("/news-sitemap.xml").text
    # EN в переключателе языков на обычных страницах.
    assert 'href="/en"' in web.get("/").text
    # Скрытый в админке сюжет пропадает и из английского раздела.
    conn.execute("UPDATE stories SET hidden = 1")
    conn.commit()
    assert web.get(en_path(row)).status_code == 404


def test_duplicate_and_skip_are_recorded_not_shown(conn):
    three(conn)
    three(conn, "Prezident Türkiyə nümayəndə heyətini Bakıda qəbul edib")
    assert english.run(conn, NOW, fake(reply="DUPLICATE")) == {"en": 0, "en_skipped": 2}
    assert {r["status"] for r in conn.execute("SELECT status FROM en_news")} == {"dup"}
    from gapp.web import app
    assert "first English summaries" in TestClient(app).get("/en").text


def test_known_titles_are_sent_for_dedup(conn):
    three(conn)
    english.run(conn, NOW, fake(reply=REPLY))
    three(conn, "Prezident Türkiyə nümayəndə heyətini Bakıda qəbul edib")
    client = fake(reply="DUPLICATE")
    english.run(conn, NOW, client)
    assert "- President Aliyev receives Turkish delegation in Baku" in client.messages.calls[0]["messages"][0]["content"]


def test_parse_rejects_bad_answers():
    assert english.parse("SKIP")[0] == "skip"
    assert english.parse("**DUPLICATE**")[0] == "dup"
    assert english.parse("HEADLINE: Президент\nTEXT: " + "Текст по-русски. " * 10)[0] == "failed"
    assert english.parse("Some text without fields")[0] == "failed"
    status, title, text, section = english.parse("**HEADLINE:** Baku hosts forum\n**TEXT:** " + "Words here. " * 15)
    assert status == "ok" and title == "Baku hosts forum" and "*" not in text and section == ""
    reply = "HEADLINE: Baku hosts forum\nTEXT: " + "Words here. " * 15 + "\nSECTION: **Science & Tech.**"
    status, title, text, section = english.parse(reply)
    assert status == "ok" and section == "Science & tech" and "SECTION" not in text
    assert english.parse(reply.replace("Science & Tech.", "Weather"))[3] == ""
    assert english.parse(reply.replace("Science & Tech.", "economy"))[3] == "Economy"


def test_off_without_key_daily_cap_and_api_errors(conn, monkeypatch):
    for t in ("Землетрясение в Шамахы", "Футбольный клуб Карабах выиграл", "В Гяндже открыли новый мост"):
        three(conn, t + " утром")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    client = fake(reply=REPLY)
    assert english.run(conn, NOW, client) == {"en": 0, "en_skipped": 0} and not client.messages.calls
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    assert english.run(conn, NOW, fake(error=api_error(anthropic.InternalServerError, 529))) == {"en": 0, "en_skipped": 0}
    assert conn.execute("SELECT COUNT(*) FROM en_news").fetchone()[0] == 0   # попробуем снова
    monkeypatch.setattr(config, "EN_DAILY_LIMIT", 2)
    assert english.run(conn, NOW, client)["en"] == 2
    assert english.run(conn, NOW, client)["en"] == 0
    monkeypatch.setattr(config, "EN_WINDOW_HOURS", 48)
    assert english.run(conn, NOW + timedelta(hours=25), client)["en"] == 1


def test_hourly_cap_spreads_daily_limit(conn, monkeypatch):
    for t in ("Землетрясение в Шамахы", "Футбольный клуб Карабах выиграл", "В Гяндже открыли новый мост",
              "В Шеки открыли музей"):
        three(conn, t + " утром")
    monkeypatch.setattr(config, "EN_HOURLY_LIMIT", 2)
    client = fake(reply=REPLY)
    assert english.run(conn, NOW, client)["en"] == 2
    assert english.run(conn, NOW + timedelta(minutes=30), client)["en"] == 0   # час ещё не прошёл
    assert english.run(conn, NOW + timedelta(minutes=61), client)["en"] == 2


def test_section_shown_other_hidden_about_and_weather_label(conn, monkeypatch):
    three(conn)
    english.run(conn, NOW, fake(reply=REPLY + "\nSECTION: Politics"))
    three(conn, "В Гяндже прошёл фестиваль гранатов")
    english.run(conn, NOW, fake(reply=REPLY.replace("President Aliyev", "Ganja festival")))
    assert [r["section"] for r in conn.execute("SELECT section FROM en_news ORDER BY id")] == ["Politics", ""]
    conn.execute("UPDATE stories SET rubric = 'raznoe'")
    conn.commit()
    from gapp import web
    client = TestClient(web.app)
    home = client.get("/en").text
    assert "Politics · 3 outlets" in home and "Other" not in home
    assert 'href="/en/section/politics"' in home and 'href="/en/section/economy"' in home   # разделы в меню
    politics = client.get("/en/section/politics").text
    assert "President Aliyev receives" in politics and "Ganja festival" not in politics and 'class="on"' in politics
    assert "Ganja festival" not in client.get("/en/section/economy").text
    assert client.get("/en/section/nothing").status_code == 404
    assert "/en/section/politics" in client.get("/sitemap.xml").text
    row = conn.execute("SELECT * FROM en_news WHERE section = 'Politics'").fetchone()
    item = client.get(web.en_path(row)).text
    assert '"articleSection": "Politics"' in item and "Latest in English" in item and "Ganja festival" in item
    assert "Share" in item
    assert "text=President%20Aliyev" in item
    about = client.get("/en/about")
    assert about.status_code == 200 and "The English section" in about.text and '<html lang="en">' in about.text
    assert 'href="/en/about"' in home and "About (in Russian)" not in home
    assert 'hreflang="en"' in client.get("/o-proekte").text
    conn.execute("UPDATE en_news SET section = 'Politics'")
    conn.commit()
    assert "More in Politics" in client.get(web.en_path(row)).text
    monkeypatch.setattr(web, "info_strip", lambda: {"rates": None, "weather": {"temp": 4.2}})
    home = client.get("/en").text
    assert "Baku <b>+4°</b>" in home and '<div class="strip">' in home
    assert '<a class="strip" href="/kurs">' in client.get("/").text


def test_item_photo_from_article_media_not_feed_stub(conn):
    three(conn)
    english.run(conn, NOW, fake(reply=REPLY))
    conn.execute("UPDATE stories SET image = 'https://report.az/media/images/thunk_600.webp'")
    conn.commit()
    from gapp import web
    client = TestClient(web.app)
    row = conn.execute("SELECT * FROM en_news").fetchone()
    page = client.get(web.en_path(row)).text
    assert "thunk_600" not in page and "Photo:" not in page        # заглушку Report не показываем
    conn.execute("UPDATE sources SET show_text = 1")
    conn.execute("UPDATE articles SET body = ?, media = ? WHERE id = (SELECT MIN(id) FROM articles)",
                 ("Первый абзац статьи о встрече.\n\nВторой абзац статьи.",
                  '[{"type": "image", "url": "https://s1.az/uploads/2026/12/aliyev-meeting.jpg"}]'))
    conn.commit()
    page = client.get(web.en_path(row)).text
    assert 'src="https://s1.az/uploads/2026/12/aliyev-meeting.jpg"' in page and "Photo: Издание 1" in page
    assert 'og:image" content="https://s1.az/uploads/2026/12/aliyev-meeting.jpg"' in page
