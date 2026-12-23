"""Автопубликация в Instagram: карточки, расписание, истории и карусель."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from gapp import config, db, instagram, web


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "INSTAGRAM_DIR", tmp_path / "ig")
    monkeypatch.setattr(config, "INSTAGRAM_ID", "1784")
    monkeypatch.setattr(config, "INSTAGRAM_TOKEN", "EAAGSECRETTOKEN")
    monkeypatch.setattr(config, "INSTAGRAM_HOURS", [9, 14, 20])
    monkeypatch.setattr(instagram, "_sleep", lambda s: None)
    c = db.connect()
    yield c
    c.close()


def add_story(conn, title, sources, hours_ago=1, lang="ru", now=None):
    ts = ((now or datetime.now(timezone.utc)) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("INSERT INTO stories(lang, title, slug, rubric, first_at, last_at, source_count, main_source) "
                 "VALUES(?, ?, 'slug', 'politika', ?, ?, ?, 'Report.az')", (lang, title, ts, ts, sources))
    conn.commit()


def api(sent, status="FINISHED", fail_on=None):
    counter = iter(range(1000))

    def handler(request):
        if request.method == "GET":
            sent.append({"get": str(request.url)})
            return httpx.Response(200, json={"status_code": status})
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        sent.append({"url": str(request.url), "form": form})
        if fail_on and fail_on in str(request.url):
            return httpx.Response(400, json={"error": {"message": "bad", "code": 9004}})
        return httpx.Response(200, json={"id": f"id{next(counter)}"})
    return httpx.Client(transport=httpx.MockTransport(handler))


def at_baku(hour, minute=10):
    today = datetime.now(instagram.TZ).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return today.astimezone(timezone.utc)


def fill(conn, n=6, now=None):
    for i in range(n):
        add_story(conn, f"Новость номер {i} " + "очень длинный заголовок " * (i * 3), 10 - i, now=now)


def test_cards_are_jpeg_of_right_size(conn):
    fill(conn)
    now = datetime.now(timezone.utc)
    stories = instagram.pick_stories(conn, now)
    names = instagram.render(stories, now, instagram.STORY)
    assert len(names) == 6                                    # обложка + 5 историй
    img = Image.open(config.INSTAGRAM_DIR / names[3])
    assert img.format == "JPEG" and img.size == (1080, 1920)
    feed = instagram.render(stories, now)
    assert Image.open(config.INSTAGRAM_DIR / feed[0]).size == (1080, 1350)


def test_slot_schedule():
    assert instagram.slot_start(at_baku(8, 59)) is None
    assert instagram.slot_start(at_baku(9, 0)).hour == 9
    assert instagram.slot_start(at_baku(10, 59)).hour == 9
    assert instagram.slot_start(at_baku(11, 0)) is None
    assert instagram.slot_start(at_baku(20, 30)).hour == 20


def test_stories_mode_publishes_each_card_once_per_slot(conn, monkeypatch):
    monkeypatch.setattr(config, "INSTAGRAM_MODE", "stories")
    fill(conn, now=at_baku(9))  # от времени выпуска, а не от часов теста: после полуночи окно уже другое
    sent = []
    assert instagram.run(conn, api(sent), at_baku(8))["instagram"] == 0   # не время
    assert sent == []
    assert instagram.run(conn, api(sent), at_baku(9))["instagram"] == 1
    posts = [s for s in sent if "form" in s]
    media = [s for s in posts if s["url"].endswith("/1784/media")]
    assert len(media) == 6 and all(m["form"]["media_type"] == "STORIES" for m in media)
    assert media[0]["form"]["image_url"].startswith(f"{config.SITE_URL}/ig/")
    assert len([s for s in posts if s["url"].endswith("/media_publish")]) == 6
    assert all("EAAGSECRETTOKEN" not in s.get("url", "") for s in sent)
    assert conn.execute("SELECT COUNT(*) FROM instagram_posted").fetchone()[0] == 5
    # в том же окне второй раз не выходит, в следующем окне берутся новые истории
    assert instagram.run(conn, api(sent), at_baku(10))["instagram"] == 0
    for i in range(4):
        add_story(conn, f"Свежая {i}", 5, now=at_baku(14))
    assert instagram.run(conn, api(sent), at_baku(14))["instagram"] == 1


def test_feed_mode_posts_one_carousel(conn, monkeypatch):
    monkeypatch.setattr(config, "INSTAGRAM_MODE", "feed")
    fill(conn, now=at_baku(14))
    sent = []
    assert instagram.run(conn, api(sent), at_baku(14))["instagram"] == 1
    posts = [s for s in sent if "form" in s]
    carousel = [s for s in posts if s["form"].get("media_type") == "CAROUSEL"]
    assert len(carousel) == 1
    assert len(carousel[0]["form"]["children"].split(",")) == 6
    assert carousel[0]["form"]["caption"].count("ссылка в профиле") == 1
    assert len([s for s in posts if s["url"].endswith("/media_publish")]) == 1


def test_failures_and_disabled(conn, monkeypatch):
    fill(conn)
    sent = []
    assert instagram.run(conn, api(sent, fail_on="/media"), at_baku(9))["instagram"] == 0
    assert instagram.run(conn, api(sent, status="ERROR"), at_baku(9))["instagram"] == 0
    assert conn.execute("SELECT COUNT(*) FROM instagram_posted").fetchone()[0] == 0
    monkeypatch.setattr(config, "INSTAGRAM_ID", "")
    sent.clear()
    assert instagram.run(conn, api(sent), at_baku(9))["instagram"] == 0 and sent == []


def test_too_few_stories(conn):
    add_story(conn, "Одна", 5)
    add_story(conn, "Мало источников", 1)
    sent = []
    assert instagram.run(conn, api(sent), at_baku(9))["instagram"] == 0 and sent == []


def test_site_serves_cards(conn):
    fill(conn)
    name = instagram.render(instagram.pick_stories(conn, datetime.now(timezone.utc)), datetime.now(timezone.utc))[0]
    client = TestClient(web.app)
    resp = client.get(f"/ig/{name}")
    assert resp.status_code == 200 and resp.headers["content-type"] == "image/jpeg"
    assert client.get("/ig/nope.jpg").status_code == 404
    assert client.get("/ig/..%2Ftest.db").status_code == 404


def test_check_finds_account_id(monkeypatch):
    monkeypatch.setattr(config, "INSTAGRAM_ID", "")
    monkeypatch.setattr(config, "INSTAGRAM_TOKEN", "T")
    monkeypatch.setattr(config, "FACEBOOK_PAGE_ID", "476")

    def handler(request):
        return httpx.Response(200, json={"name": "AZE.NEWS",
                                         "instagram_business_account": {"id": "17841", "username": "gapp.az"}})
    out = instagram.check(httpx.Client(transport=httpx.MockTransport(handler)))
    assert "GAPP_INSTAGRAM_ID=17841" in out and "@gapp.az" in out


def test_both_mode_posts_carousel_and_stories(conn, monkeypatch):
    monkeypatch.setattr(config, "INSTAGRAM_MODE", "both")
    fill(conn, now=at_baku(20))   # истории за несколько часов до вечернего выпуска, в любое время дня
    sent = []
    assert instagram.run(conn, api(sent), at_baku(20))["instagram"] == 1
    posts = [s for s in sent if "form" in s]
    assert len([s for s in posts if s["form"].get("media_type") == "CAROUSEL"]) == 1
    assert len([s for s in posts if s["form"].get("media_type") == "STORIES"]) == 6
    assert len([s for s in posts if s["url"].endswith("/media_publish")]) == 7
    assert conn.execute("SELECT COUNT(*) FROM instagram_posted").fetchone()[0] == 5
    assert instagram.run(conn, api(sent), at_baku(21))["instagram"] == 0   # один выпуск на окно
    monkeypatch.setattr(config, "INSTAGRAM_MODE", "stories, feed")
    assert instagram.modes() == {"stories", "feed"}
    monkeypatch.setattr(config, "INSTAGRAM_MODE", "junk")
    assert instagram.modes() == {"stories"}
