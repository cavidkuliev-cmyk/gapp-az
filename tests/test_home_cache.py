"""Кэш главной: страница собирается раз в 30 секунд, а просмотры всё равно считаются."""
from fastapi.testclient import TestClient

from gapp import config, db, views, web

HUMAN = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120.0", "Accept-Language": "ru"}


def test_home_served_from_cache_and_views_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(web, "HOME_CACHE_SECONDS", 30)
    db.connect().close()
    calls = []
    real = web.build_home
    monkeypatch.setattr(web, "build_home", lambda *a: calls.append(a) or real(*a))
    client = TestClient(web.app)
    first, second = client.get("/", headers=HUMAN), client.get("/", headers=HUMAN)
    assert first.status_code == second.status_code == 200
    assert first.text == second.text
    assert len(calls) == 1
    client.get("/az", headers=HUMAN)
    assert len(calls) == 2                                   # у каждой версии свой кэш
    with db.session() as conn:
        row = conn.execute("SELECT views FROM views WHERE day = ? AND kind = 'section:home'", (views.today(),)).fetchone()
    assert row["views"] == 3
