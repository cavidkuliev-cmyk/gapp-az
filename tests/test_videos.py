"""Раздел «Видео»: сбор популярных роликов и страницы."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from gapp import collector, config, db, videos


def api_item(video_id, hours_ago, views, title="Ролик", channel="Канал", duration="PT3M5S", live="none"):
    published = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"id": video_id, "snippet": {"title": title, "channelTitle": channel, "channelId": "UC1",
                                         "publishedAt": published, "liveBroadcastContent": live},
            "statistics": {"viewCount": str(views), "likeCount": "5"}, "contentDetails": {"duration": duration}}


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "YOUTUBE_API_KEY", "TESTKEY")
    c = db.connect()
    yield c
    c.close()


def api_client(pages, calls, routes=None):
    def handler(request):
        assert "TESTKEY" not in str(request.url)               # ключ не должен попасть в адрес (и в журнал)
        assert request.headers["x-goog-api-key"] == "TESTKEY"
        if "chart" not in request.url.params:      # поиск канала, список загрузок, данные роликов по id
            extra = (routes or {}).get(request.url.path.rsplit("/", 1)[-1], {"items": []})
            return httpx.Response(200, json=extra(request) if callable(extra) else extra)
        calls.append(dict(request.url.params))
        category = request.url.params.get("videoCategoryId", "")
        if category == "20":
            return httpx.Response(400, json={"error": {"errors": [{"reason": "videoChartNotFound"}]}})
        return httpx.Response(200, json=pages.get(category, {"items": []}))
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_parse_duration_and_items():
    assert videos.parse_duration("PT1H2M3S") == 3723 and videos.parse_duration("PT45S") == 45
    assert videos.parse_duration("P0D") == 0 and videos.parse_duration("junk") == 0
    payload = {"items": [api_item("abcdefghijk", 2, 1500, title="Заголовок <b>с тегом</b>"),
                         api_item("bad id", 2, 1), api_item("zzzzzzzzzzz", 1, 1, live="upcoming")]}
    parsed = videos.parse_videos(payload)
    assert len(parsed) == 1 and parsed[0]["title"] == "Заголовок с тегом" and parsed[0]["duration"] == 185


def test_no_key_means_no_requests(conn, monkeypatch):
    monkeypatch.setattr(config, "YOUTUBE_API_KEY", "")
    calls = []
    stats = videos.collect_videos(conn, api_client({}, calls), datetime.now(timezone.utc))
    assert stats["videos"] == 0 and calls == []


def test_collect_saves_videos_and_respects_interval(conn):
    calls = []
    pages = {"": {"items": [api_item("aaaaaaaaaaa", 3, 9000), api_item("bbbbbbbbbbb", 30, 800000)]},
             "10": {"items": [api_item("ccccccccccc", 5, 120)]}}
    now = datetime.now(timezone.utc)
    stats = videos.collect_videos(conn, api_client(pages, calls), now)
    assert stats["videos"] == 3 and stats["video_errors"] == 0
    assert {c["regionCode"] for c in calls} == {"AZ"} and all(c["chart"] == "mostPopular" for c in calls)
    assert conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 3
    again = []
    assert videos.collect_videos(conn, api_client(pages, again), now + timedelta(minutes=10))["videos"] == 0
    assert again == []
    assert videos.collect_videos(conn, api_client(pages, again), now + timedelta(minutes=61))["videos"] == 3


def test_key_never_reaches_the_log(conn, caplog):
    calls = []
    with caplog.at_level("INFO"):  # на уровне INFO библиотека httpx пишет адрес каждого запроса
        videos.collect_videos(conn, api_client({"": {"items": []}}, calls), datetime.now(timezone.utc))
    assert calls and "HTTP Request" in caplog.text            # журнал httpx действительно перехвачен
    assert "TESTKEY" not in caplog.text and "key=" not in caplog.text


def test_bad_key_stops_without_leaking_it(conn, caplog):
    def handler(request):
        return httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with caplog.at_level("INFO"):
        stats = videos.collect_videos(conn, client, datetime.now(timezone.utc))
    assert stats["video_errors"] == 1 and "TESTKEY" not in caplog.text


def test_video_pages(conn):
    now = datetime.now(timezone.utc)
    videos.save_videos(conn, videos.parse_videos({"items": [
        api_item("aaaaaaaaaaa", 3, 9000, title="Свежий хит"),
        api_item("bbbbbbbbbbb", 30, 800000, title="Старый ролик"),
        api_item("ccccccccccc", 2, 1500000, title="Главный ролик", channel="Канал Z")]}), now, popular=1)
    conn.commit()
    from gapp.web import app
    client = TestClient(app)
    page = client.get("/video")
    assert page.status_code == 200 and "Главный ролик" in page.text and "Свежий хит" in page.text
    assert "Старый ролик" not in page.text                       # старше 24 часов
    assert page.text.index("Главный ролик") < page.text.index("Свежий хит")   # по просмотрам
    assert "1,5 млн просмотров" in page.text and "https://i.ytimg.com/vi/aaaaaaaaaaa/mqdefault.jpg" in page.text
    assert 'href="/video"' in client.get("/").text and 'href="/video"' in client.get("/az").text
    item = client.get("/video/aaaaaaaaaaa")
    assert item.status_code == 200 and "youtube-nocookie.com/embed/aaaaaaaaaaa" in item.text
    assert 'content="noindex, follow"' in item.text
    assert client.get("/video/nothing12345").status_code == 404 and client.get("/video/x").status_code == 404
    assert "/video</loc>" in client.get("/sitemap.xml").text


def test_video_page_empty(conn):
    from gapp.web import app
    assert "Пока нет данных" in TestClient(app).get("/video").text


def test_az_flag_and_channel_discovery(conn):
    now = datetime.now(timezone.utc)
    items = [api_item("aaaaaaaaaaa", 2, 900, title="Xəbər: Bakıda yeni yol açıldı", channel="Xəbər TV"),
             api_item("bbbbbbbbbbb", 2, 900, title="Turning a drawing into real life", channel="MrBeast")]
    items[0]["snippet"]["channelId"], items[1]["snippet"]["channelId"] = "UCaz000000000000000000", "UCen000000000000000000"
    pages = {"": {"items": items}}
    videos.collect_videos(conn, api_client(pages, []), now)
    channels = conn.execute("SELECT id, origin FROM video_channels").fetchall()
    assert [tuple(c) for c in channels] == [("UCaz000000000000000000", "auto")]
    flags = dict(conn.execute("SELECT id, is_az FROM videos").fetchall())
    assert flags == {"aaaaaaaaaaa": 1, "bbbbbbbbbbb": 0}


def test_seed_channels_resolved_once_and_uploads_collected(conn, tmp_path):
    now = datetime.now(timezone.utc)
    seeds = tmp_path / "channels.yaml"
    seeds.write_text("channels:\n  - ANS TV\n  - Нет Такого\n", encoding="utf-8")
    searches = []

    def search(request):
        searches.append(request.url.params["q"])
        return {"items": [
            {"snippet": {"channelId": "UCfake0000000000000000", "channelTitle": "ANS TV fans"}},
            {"snippet": {"channelId": "UCans00000000000000000", "channelTitle": "ANS TV"}}]} if "ANS" in searches[-1] \
            else {"items": []}

    client = api_client({}, [], routes={"search": search})
    assert videos.resolve_seeds(conn, client, now, seeds) == 1
    assert conn.execute("SELECT id, seed_name FROM video_channels").fetchall()[0][0] == "UCans00000000000000000"
    videos.resolve_seeds(conn, client, now + timedelta(hours=1), seeds)
    assert searches == ["ANS TV", "Нет Такого"]                       # повторно не ищем, ни найденный, ни пустой

    fresh = (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = (now - timedelta(hours=40)).strftime("%Y-%m-%dT%H:%M:%SZ")
    requested = []

    def uploads(request):
        assert request.url.params["playlistId"] == "UUans00000000000000000"
        return {"items": [{"contentDetails": {"videoId": "ccccccccccc", "videoPublishedAt": fresh}},
                          {"contentDetails": {"videoId": "ddddddddddd", "videoPublishedAt": old}}]}

    def by_id(request):
        requested.append(request.url.params["id"])
        return {"items": [api_item("ccccccccccc", 3, 4000, title="Xəbər buraxılışı", channel="ANS TV")]}

    client = api_client({}, [], routes={"playlistItems": uploads, "videos": by_id})
    assert videos.collect_channels(conn, client, now)["channel_videos"] == 1
    assert requested == ["ccccccccccc"]                                # старое видео не запрашивается
    assert conn.execute("SELECT from_channel, popular FROM videos").fetchone()[:] == (1, 0)


def test_video_tabs_and_neighbours(conn):
    now = datetime.now(timezone.utc)
    videos.save_videos(conn, videos.parse_videos({"items": [api_item("aaaaaaaaaaa", 2, 900, title="Мировой хит"),
                                                            api_item("bbbbbbbbbbb", 3, 800, title="Второй хит")]}),
                       now, popular=1)
    videos.save_videos(conn, videos.parse_videos({"items": [
        api_item("ccccccccccc", 2, 700, title="Xəbər buraxılışı", channel="ANS TV")]}), now, from_channel=1)
    conn.commit()
    from gapp.web import app
    client = TestClient(app)
    popular = client.get("/video").text
    assert "Мировой хит" in popular and "Xəbər buraxılışı" not in popular
    assert 'href="/video/channels"' in popular                      # кнопка второго раздела
    channels = client.get("/video/channels").text
    assert "Xəbər buraxılışı" in channels and "Мировой хит" not in channels
    item = client.get("/video/aaaaaaaaaaa").text
    assert "Другие видео" in item and "Второй хит" in item          # рядом другие ролики того же списка
    assert "Xəbər buraxılışı" not in item
    assert "/video/channels" in client.get("/sitemap.xml").text


def test_blocked_channels(tmp_path):
    import sqlite3
    from datetime import datetime, timezone
    from gapp import videos
    yaml_path = tmp_path / "ch.yaml"
    yaml_path.write_text("channels:\n  - ANS TV\n  - Meydan TV\nblocked:\n  - Meydan TV\n", encoding="utf-8")
    assert videos.load_seed_names(yaml_path) == ["ANS TV"]
    assert videos.load_blocked(yaml_path) == {"meydantv"}
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE videos(id TEXT, channel TEXT)")
    conn.execute("CREATE TABLE video_channels(id TEXT, title TEXT)")
    conn.executemany("INSERT INTO videos VALUES(?,?)", [("a", "Meydan TV"), ("b", "ANS TV")])
    conn.executemany("INSERT INTO video_channels VALUES(?,?)", [("UC1", "meydan  tv"), ("UC2", "ANS TV")])
    assert videos.purge_blocked(conn, yaml_path) == 1
    assert [r[0] for r in conn.execute("SELECT id FROM videos")] == ["b"]
    assert [r[0] for r in conn.execute("SELECT id FROM video_channels")] == ["UC2"]
