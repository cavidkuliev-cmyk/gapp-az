"""Автопубликация в Telegram."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from gapp import config, db, telegram


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", "123:SECRETTOKEN")
    monkeypatch.setattr(config, "TELEGRAM_CHANNEL", "@gappaznews")
    c = db.connect()
    yield c
    c.close()


def add_story(conn, title, sources, hours_ago=1, lang="ru"):
    ts = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("INSERT INTO stories(lang, title, slug, rubric, first_at, last_at, source_count, main_source) "
                 "VALUES(?, ?, 'slug', 'politika', ?, ?, ?, 'Источник')", (lang, title, ts, ts, sources))
    conn.commit()


def client_with(sent, status=200):
    def handler(request):
        sent.append({"url": str(request.url), "body": json.loads(request.content)})
        return httpx.Response(status, json={"ok": status == 200})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_posts_best_story_once(conn):
    add_story(conn, "Маленькая <b>новость</b>", 4)
    add_story(conn, "Большая новость", 7)
    add_story(conn, "Слишком мало источников", 2)
    add_story(conn, "Старая", 9, hours_ago=20)
    sent = []
    now = datetime.now(timezone.utc)
    assert telegram.post_top_story(conn, client_with(sent), now)["telegram"] == 1
    assert "Большая новость" in sent[0]["body"]["text"] and sent[0]["body"]["chat_id"] == "@gappaznews"
    assert "/novost/slug-" in sent[0]["body"]["text"]
    assert telegram.post_top_story(conn, client_with(sent), now)["telegram"] == 1
    assert "&lt;b&gt;" in sent[1]["body"]["text"]          # разметка в заголовке экранируется
    assert telegram.post_top_story(conn, client_with(sent), now)["telegram"] == 0   # больше подходящих нет


def test_failure_is_not_recorded_and_disabled_without_token(conn, monkeypatch):
    add_story(conn, "Новость", 5)
    now = datetime.now(timezone.utc)
    sent = []
    assert telegram.post_top_story(conn, client_with(sent, status=403), now)["telegram"] == 0
    assert conn.execute("SELECT COUNT(*) FROM telegram_posted").fetchone()[0] == 0
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", "")
    assert telegram.post_top_story(conn, client_with(sent), now)["telegram"] == 0 and len(sent) == 1


def test_daily_limit(conn, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_PER_DAY", 1)
    add_story(conn, "Раз", 5)
    add_story(conn, "Два", 5)
    sent = []
    now = datetime.now(timezone.utc)
    telegram.post_top_story(conn, client_with(sent), now)
    assert telegram.post_top_story(conn, client_with(sent), now)["telegram"] == 0


def test_token_never_reaches_the_log(conn, caplog):
    add_story(conn, "Новость", 5)
    with caplog.at_level("INFO"):
        telegram.post_top_story(conn, client_with([]), datetime.now(timezone.utc))
    assert "HTTP Request" in caplog.text and "SECRETTOKEN" not in caplog.text
