"""Блок «Самое читаемое» на главной: только по честным просмотрам и только когда данных достаточно."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from gapp import config, db, views
from gapp.collector import ingest


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    c = db.connect()
    c.execute("INSERT INTO sources(id, name, site) VALUES(1, 'Источник', 'https://a.az')")
    c.execute("INSERT INTO sources(id, name, site, lang) VALUES(2, 'Mənbə', 'https://b.az', 'az')")
    c.commit()
    yield c
    c.close()


def make(conn, n, lang="ru", source=1):
    words = ["Президент", "Футболисты", "Синоптики", "Нефтяники", "Врачи", "Учёные"]
    ingest(conn, source, {"title": f"{words[n]} сообщили о номер {n} событии", "url": f"https://a.az/{n}",
                          "summary": "", "image": "", "rubric": "obshestvo",
                          "published_at": datetime.now(timezone.utc) - timedelta(minutes=n)})
    conn.commit()
    return conn.execute("SELECT id FROM stories ORDER BY id DESC LIMIT 1").fetchone()[0]


def test_block_hidden_until_enough_data_then_ranked(conn):
    from gapp.web import app
    web = TestClient(app)
    ids = [make(conn, n) for n in range(4)]
    assert "Самое читаемое" not in web.get("/").text
    for story, count in zip(ids, (10, 5, 4, 1)):            # у последней меньше порога
        for _ in range(count):
            views._add(conn, views.today(), "story", story)
    conn.commit()
    page = web.get("/").text
    assert "Самое читаемое" in page
    block = page[page.index('class="pop"'):]
    block = block[:block.index("</ol>")]
    assert block.index("номер 0 ") < block.index("номер 1 ") < block.index("номер 2 ") and "номер 3 " not in block
    assert "Самое читаемое" not in web.get("/?page=2").text


def test_other_language_and_hidden_not_mixed(conn):
    from gapp.web import app
    ids = [make(conn, n) for n in range(3)]
    for story in ids:
        for _ in range(5):
            views._add(conn, views.today(), "story", story)
    conn.execute("UPDATE stories SET hidden = 1 WHERE id = ?", (ids[0],))
    conn.commit()
    web = TestClient(app)
    assert "Самое читаемое" not in web.get("/").text       # скрытая история не считается, осталось две
    assert "Ən çox oxunan" not in web.get("/az").text
