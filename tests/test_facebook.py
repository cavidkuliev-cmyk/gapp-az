"""Автопубликация на страницу Facebook."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from gapp import config, db, facebook


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "FACEBOOK_TOKEN", "EAAGSECRETTOKEN")
    monkeypatch.setattr(config, "FACEBOOK_PAGE_ID", "123456")
    c = db.connect()
    yield c
    c.close()


def add_story(conn, title, sources, hours_ago=1, lang="ru"):
    ts = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("INSERT INTO stories(lang, title, slug, rubric, first_at, last_at, source_count, main_source) "
                 "VALUES(?, ?, 'slug', 'politika', ?, ?, ?, 'Источник')", (lang, title, ts, ts, sources))
    conn.commit()


def client_with(sent, status=200, body=None):
    def handler(request):
        sent.append({"url": str(request.url), "form": {k: v[0] for k, v in parse_qs(request.content.decode()).items()}})
        return httpx.Response(status, json=body if body is not None else {"id": "123456_789"})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_posts_best_story_with_gap(conn):
    add_story(conn, "Маленькая новость", 4)
    add_story(conn, "Большая новость", 7)
    add_story(conn, "Мало источников", 2)
    add_story(conn, "Старая", 9, hours_ago=20)
    sent = []
    now = datetime.now(timezone.utc)
    assert facebook.post_top_story(conn, client_with(sent), now)["facebook"] == 1
    assert sent[0]["url"] == "https://graph.facebook.com/v26.0/123456/feed"
    assert sent[0]["form"]["message"].startswith("Большая новость\n\n7 изданий")
    assert "/novost/slug-" in sent[0]["form"]["link"]
    assert "EAAGSECRETTOKEN" not in sent[0]["url"]           # токен только в теле запроса
    assert conn.execute("SELECT post_id FROM facebook_posted").fetchone()[0] == "123456_789"
    # следующая история не раньше, чем через FACEBOOK_GAP_MINUTES
    assert facebook.post_top_story(conn, client_with(sent), now + timedelta(minutes=30))["facebook"] == 0
    assert facebook.post_top_story(conn, client_with(sent), now + timedelta(minutes=91))["facebook"] == 1
    assert "Маленькая новость" in sent[1]["form"]["message"]


def test_failure_is_not_recorded_and_disabled_without_token(conn, monkeypatch, caplog):
    add_story(conn, "Новость", 5)
    now = datetime.now(timezone.utc)
    sent = []
    err = {"error": {"message": "Error validating access token", "code": 190}}
    with caplog.at_level("WARNING"):
        assert facebook.post_top_story(conn, client_with(sent, 400, err), now)["facebook"] == 0
    assert "код 190" in caplog.text and "новый" in caplog.text
    assert conn.execute("SELECT COUNT(*) FROM facebook_posted").fetchone()[0] == 0
    monkeypatch.setattr(config, "FACEBOOK_TOKEN", "")
    assert facebook.post_top_story(conn, client_with(sent), now)["facebook"] == 0 and len(sent) == 1


def test_daily_limit(conn, monkeypatch):
    monkeypatch.setattr(config, "FACEBOOK_PER_DAY", 1)
    monkeypatch.setattr(config, "FACEBOOK_GAP_MINUTES", 0)
    add_story(conn, "Раз", 5)
    add_story(conn, "Два", 5)
    sent = []
    now = datetime.now(timezone.utc)
    facebook.post_top_story(conn, client_with(sent), now)
    assert facebook.post_top_story(conn, client_with(sent), now + timedelta(minutes=5))["facebook"] == 0


def test_check_hides_token_in_log(conn, caplog):
    with caplog.at_level("INFO"):
        out = facebook.check(client_with([], body={"id": "123456", "name": "AzeNews"}))
    assert "AzeNews" in out
    assert "HTTP Request" in caplog.text and "EAAGSECRETTOKEN" not in caplog.text


def test_az_language(conn, monkeypatch):
    monkeypatch.setattr(config, "FACEBOOK_LANG", "az")
    add_story(conn, "Rus xəbəri", 6)
    add_story(conn, "Azərbaycan xəbəri", 5, lang="az")
    sent = []
    facebook.post_top_story(conn, client_with(sent), datetime.now(timezone.utc))
    assert sent[0]["form"]["message"].startswith("Azərbaycan xəbəri\n\n5 nəşr bu barədə yazır")
    assert "/az/" in sent[0]["form"]["link"]


def test_digest_every_two_hours(conn):
    for i in range(7):
        add_story(conn, f"Новость {i}", 2 + i)
    add_story(conn, "Давняя", 9, hours_ago=3)
    add_story(conn, "Одно издание", 1)
    sent = []
    now = datetime.now(timezone.utc)
    assert facebook.run(conn, client_with(sent), now)["facebook"] == 1
    text = sent[0]["form"]["message"]
    assert "link" not in sent[0]["form"]
    assert text.startswith("Главное за последние часы на Gapp.az\n\n1. Новость 6\n")
    assert "5. Новость 2\n" in text and "Новость 1" not in text and "Давняя" not in text
    assert text.count("/novost/slug-") == 5
    assert conn.execute("SELECT COUNT(DISTINCT story_id) FROM facebook_posted").fetchone()[0] == 5
    # через час подборки нет, через два — нет новых историй (осталось 2 из 7, меньше трёх)
    assert facebook.run(conn, client_with(sent), now + timedelta(hours=1))["facebook"] == 0
    for i in range(3):
        add_story(conn, f"Свежая {i}", 3, hours_ago=-1.5)
    assert facebook.run(conn, client_with(sent), now + timedelta(minutes=121))["facebook"] == 1
    assert "Новость 6" not in sent[1]["form"]["message"]


def test_digest_ignore_gap_for_manual_run(conn):
    for i in range(4):
        add_story(conn, f"Новость {i}", 3)
    now = datetime.now(timezone.utc)
    sent = []
    conn.execute("INSERT INTO facebook_posted(story_id, posted_at) VALUES(999, ?)", (facebook.iso(now),))
    assert facebook.post_digest(conn, client_with(sent), now)["facebook"] == 0
    assert facebook.post_digest(conn, client_with(sent), now, ignore_gap=True)["facebook"] == 1
