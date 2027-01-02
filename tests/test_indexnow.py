import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from gapp import config, db, indexnow

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "INDEXNOW_ON", True)
    monkeypatch.setattr(config, "INDEX_NEED_RECAP", True)
    monkeypatch.setattr(config, "INDEXNOW_ENDPOINTS", ["https://www.bing.com/indexnow", "https://yandex.com/indexnow"])
    c = db.connect()
    yield c
    c.close()


def story(conn, sid, sources=2, recap="Пересказ.", hours_ago=1, lang="ru", hidden=0):
    at = indexnow.iso(NOW - timedelta(hours=hours_ago))
    conn.execute(
        "INSERT INTO stories(id, slug, title, summary, image, rubric, main_source, source_count, article_count, "
        "first_at, last_at, lang, recap, hidden) VALUES(?, ?, 'Т', '', '', 'ekonomika', 'И', ?, ?, ?, ?, ?, ?, ?)",
        (sid, f"syuzhet-{sid}", sources, sources, at, at, lang, recap, hidden))
    conn.commit()


def fake_client(codes, calls):
    def handler(request):
        calls.append((str(request.url), json.loads(request.content)))
        return httpx.Response(codes.get(request.url.host, 200))
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_sends_only_fresh_indexable_stories_once(conn):
    story(conn, 1)
    story(conn, 2, lang="az")
    story(conn, 3, sources=1)              # одно издание: noindex
    story(conn, 4, recap="")               # без «Кратко»: noindex
    story(conn, 5, hidden=1)
    story(conn, 6, hours_ago=72)           # старый
    calls = []
    assert indexnow.run(conn, fake_client({}, calls), NOW) == {"indexnow": 2}
    assert [url for url, _ in calls] == config.INDEXNOW_ENDPOINTS
    body = calls[0][1]
    key = indexnow.get_key(conn)
    assert body["host"] == "gapp.az" and body["key"] == key and len(key) == 32
    assert body["keyLocation"] == f"https://gapp.az/{key}.txt"
    assert sorted(body["urlList"]) == ["https://gapp.az/az/xeber/syuzhet-2-2", "https://gapp.az/novost/syuzhet-1-1"]
    calls.clear()
    assert indexnow.run(conn, fake_client({}, calls), NOW) == {"indexnow": 0} and calls == []
    conn.execute("UPDATE stories SET recap = 'Теперь есть.' WHERE id = 4")
    indexnow.run(conn, fake_client({}, calls), NOW)
    assert calls[0][1]["urlList"] == ["https://gapp.az/novost/syuzhet-4-4"]


def test_one_engine_accepting_is_enough(conn):
    story(conn, 1)
    calls = []
    assert indexnow.run(conn, fake_client({"yandex.com": 403}, calls), NOW) == {"indexnow": 1}


def test_pause_after_all_refuse(conn):
    story(conn, 1)
    calls = []
    client = fake_client({"www.bing.com": 403, "yandex.com": 429}, calls)
    assert indexnow.run(conn, client, NOW) == {"indexnow": 0} and len(calls) == 2
    calls.clear()
    assert indexnow.run(conn, client, NOW + timedelta(minutes=30)) == {"indexnow": 0} and calls == []
    ok = fake_client({}, calls)
    assert indexnow.run(conn, ok, NOW + timedelta(minutes=61)) == {"indexnow": 1}


def test_network_error_does_not_raise(conn):
    story(conn, 1)

    def boom(request):
        raise httpx.ConnectError("нет сети")
    assert indexnow.run(conn, httpx.Client(transport=httpx.MockTransport(boom)), NOW) == {"indexnow": 0}


def test_off_switch(conn, monkeypatch):
    monkeypatch.setattr(config, "INDEXNOW_ON", False)
    story(conn, 1)
    calls = []
    assert indexnow.run(conn, fake_client({}, calls), NOW) == {"indexnow": 0} and calls == []


def test_key_file_served(conn):
    from gapp.web import app
    client = TestClient(app)
    assert client.get("/0123456789abcdef0123456789abcdef.txt").status_code in (404, 410)
    key = indexnow.get_key(conn)
    r = client.get(f"/{key}.txt")
    assert r.status_code == 200 and r.text == key and r.headers["content-type"].startswith("text/plain")
    assert client.get("/robots.txt").text.startswith("User-agent")
    assert client.get("/other.txt").status_code in (404, 410)


def test_refusal_reason_is_kept(conn):
    story(conn, 1)

    def handler(request):
        if request.url.host == "www.bing.com":
            return httpx.Response(403, json={"code": "UserForbiddedToAccessSite", "message": "Key not valid"})
        return httpx.Response(202)
    assert indexnow.run(conn, httpx.Client(transport=httpx.MockTransport(handler)), NOW) == {"indexnow": 1}
    last = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'indexnow_last'").fetchone()[0])
    assert last["result"]["https://www.bing.com/indexnow"].startswith("403 ")
    assert "UserForbiddedToAccessSite" in last["result"]["https://www.bing.com/indexnow"]
    assert last["result"]["https://yandex.com/indexnow"] == "202"
