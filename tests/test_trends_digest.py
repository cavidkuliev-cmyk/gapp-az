"""Тренд-радар «О чём пишут сейчас» и дайджест дня."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from gapp import config, db, digest, trends
from gapp.collector import ingest

NOW = datetime.now(timezone.utc)
EVENING = datetime(2026, 12, 1, 17, 0, tzinfo=timezone.utc)      # 21:00 по Баку


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", "123:SECRETTOKEN")
    monkeypatch.setattr(config, "TELEGRAM_CHANNEL", "@gappaznews")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "DIGEST_AI", True)
    monkeypatch.setattr(config, "DIGEST_TELEGRAM", True)
    c = db.connect()
    for n in range(1, 6):
        c.execute("INSERT INTO sources(id, name, site) VALUES(?, ?, ?)", (n, f"Издание {n}", f"https://s{n}.az"))
    c.execute("INSERT INTO sources(id, name, site, lang) VALUES(9, 'Nəşr', 'https://az.az', 'az')")
    c.commit()
    yield c
    c.close()


def add(conn, source, title, hours_ago, now=NOW, summary=""):
    ingest(conn, source, {"title": title, "url": f"https://s{source}.az/{abs(hash((title, hours_ago)))}",
                          "summary": summary, "image": "", "rubric": "politika",
                          "published_at": now - timedelta(hours=hours_ago)}, now)
    conn.commit()


def test_trend_is_a_name_that_spiked(conn):
    for n in range(1, 6):                                   # всплеск: пять изданий за последние часы
        add(conn, n, f"В Гяндже открыли новый мост через реку, вариант {n}", 1)
    for k in range(1, 25):                                  # привычный фон: «Баку» пишут всегда
        add(conn, 1 + k % 5, f"Власти рассказали про Баку, жители ждут планы номер {k}", 6 + k * 1.7)
    for n in range(1, 5):
        add(conn, n, f"Жители обсуждают Баку и погоду, выпуск {n}", 2)
    items = trends.compute(conn, "ru", NOW)
    assert [i["name"] for i in items] == ["Гяндже"]          # «мост» и «жители» не имена, «Баку» не вырос
    assert items[0]["count"] == 5 and items[0]["sources"] == 5 and items[0]["q"] == "Гяндже"
    assert trends.compute(conn, "az", NOW) == []


def test_one_event_one_line_with_full_name(conn):
    for k in range(1, 13):                                  # фон: имя встречается и в обычные дни
        add(conn, 1 + k % 5, f"Президент Ильхам Алиев принял посла, встреча номер {k}", 6 + k * 3.5)
    titles = ["Дональд Трамп назвал Ильхама Алиева великим лидером", "Ильхам Алиев: Трамп - настоящий миротворец",
              "Президент Ильхам Алиев встретился с Дональдом Трампом", "Ильхам Алиев подарил Дональду Трампу ковёр",
              "Алиев: Маршрут TRIPP будет реализован", "Президент Ильхам Алиев: TRIPP станет маршрутом мира"]
    for n, title in enumerate(titles * 2):
        add(conn, 1 + n % 5, title + (" - подробности" if n >= len(titles) else ""), 1 + n * 0.1)
    names = [i["name"] for i in trends.compute(conn, "ru", NOW)]
    assert names == ["Дональд Трамп", "TRIPP"]              # не «Президент», не «Ильхам» и «Трампу» по отдельности


def test_trends_live_on_their_own_page_not_on_home(conn):
    from gapp.web import app
    for n in range(1, 6):
        add(conn, n, f"Команда Карабах выиграла матч, отчёт {n}", 1)
    web = TestClient(app)
    assert "Сейчас заметных всплесков нет" in web.get("/trendy").text     # пока сборщик не посчитал
    assert trends.refresh(conn, NOW)["trends"] == 1
    page = web.get("/trendy").text
    assert ">Карабах</a>" in page and "5 публикаций" in page
    home = web.get("/").text
    assert 'class="trends"' not in home and ">Карабах</a>" not in home    # на главной блока нет
    assert "Hazırda nəzərəçarpan artım yoxdur" in web.get("/az/trendler").text
    conn.execute("UPDATE stories SET hidden = 1")
    conn.commit()
    assert ">Карабах</a>" not in web.get("/trendy").text     # скрытый в админке сюжет не показывается


def test_trends_go_to_telegram_hourly_only_when_changed(conn, monkeypatch):
    for n in range(1, 6):
        add(conn, n, f"Команда <Карабах> выиграла матч, отчёт {n}", 1)
    trends.refresh(conn, NOW)
    sent = []
    assert trends.post_telegram(conn, claude(sent, []), NOW) == {"trends_telegram": 1}
    text = sent[0]["body"]["text"]
    assert "О чём пишут сейчас" in text and "1. <b>Карабах</b> · 5 публикаций" in text
    assert "&lt;Карабах&gt;" in text and "/novost/" in text and text.endswith("/trendy")
    assert trends.post_telegram(conn, claude(sent, []), NOW + timedelta(minutes=30))["trends_telegram"] == 0   # рано
    later = NOW + timedelta(minutes=61)
    trends.refresh(conn, later)
    assert trends.post_telegram(conn, claude(sent, []), later)["trends_telegram"] == 0    # темы те же
    for n in range(1, 6):
        add(conn, n, f"В городе Шуша открыли музей, репортаж {n}", 0.5, later)
    trends.refresh(conn, later)
    assert trends.post_telegram(conn, claude(sent, []), later)["trends_telegram"] == 1 and "Шуша" in sent[1]["body"]["text"]
    assert "Карабах" not in sent[1]["body"]["text"]          # уже отправленная тема повторно не уходит
    monkeypatch.setattr(config, "TRENDS_TELEGRAM", False)
    assert trends.post_telegram(conn, claude(sent, []), later + timedelta(hours=3))["trends_telegram"] == 0 and len(sent) == 2


def seed_day(conn, now=EVENING, count=4):
    for k in range(count):
        topic = ["Парламент принял бюджет", "Сборная выиграла турнир", "Синоптики обещают снег", "Открыт новый завод"][k]
        for n in range(1, 3 + k):
            add(conn, n, f"{topic} страны", 2 + k, now, summary=f"Анонс издания о событии: {topic.lower()}.")


def claude(sent, texts, status=200):
    def handler(request):
        body = json.loads(request.content)
        sent.append({"url": str(request.url), "body": body, "headers": dict(request.headers)})
        if "anthropic" in str(request.url):
            return httpx.Response(status, json={"content": [{"type": "text", "text": json.dumps(texts, ensure_ascii=False)}]})
        return httpx.Response(200, json={"ok": True})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_digest_without_key_once_a_day_and_telegram(conn):
    seed_day(conn)
    sent = []
    morning = EVENING.replace(hour=10)
    assert digest.run(conn, claude(sent, []), morning) == {"digest": 0, "digest_telegram": 0}
    assert digest.run(conn, claude(sent, []), EVENING) == {"digest": 1, "digest_telegram": 1}
    assert digest.run(conn, claude(sent, []), EVENING + timedelta(minutes=5)) == {"digest": 0, "digest_telegram": 0}
    assert len(sent) == 1 and "api.telegram.org" in sent[0]["url"]      # без ключа к Claude не ходим
    text = sent[0]["body"]["text"]
    assert "Главное за день · 1 декабря" in text and "/novost/" in text and "/daydzhest" in text
    assert text.index("Открыт новый завод") < text.index("Парламент принял бюджет")   # больше изданий выше
    from gapp.web import app
    web = TestClient(app)
    page = web.get("/daydzhest").text
    assert "Главное за день: 1 декабря 2026" in page and "Открыт новый завод" in page and "с помощью ИИ" not in page
    assert web.get("/daydzhest/2026-12-01").status_code == 200
    assert web.get("/daydzhest/2026-11-30").status_code == 404 and web.get("/daydzhest/x").status_code == 404
    assert "Дайджест дня →" not in web.get("/").text and "/daydzhest</loc>" in web.get("/sitemap.xml").text
    assert "noindex" in web.get("/az/xulase").text           # азербайджанского дайджеста ещё нет


def test_digest_with_claude(conn, monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    seed_day(conn)
    sent = []
    texts = [f"Пересказ <b>номер</b> {n}." for n in range(4)]
    assert digest.run(conn, claude(sent, texts), EVENING)["digest"] == 1
    call = sent[0]
    assert call["headers"]["x-api-key"] == "sk-test" and call["body"]["model"] == config.DIGEST_MODEL
    assert "Событие 4" in call["body"]["messages"][0]["content"] and "Анонс издания" in call["body"]["messages"][0]["content"]
    item = digest.load(conn, "ru")
    assert item["ai"] and [i["text"] for i in item["items"]] == texts
    assert "Пересказ &lt;b&gt;номер&lt;/b&gt; 0." in sent[1]["body"]["text"]      # в Telegram разметка экранируется
    from gapp.web import app
    assert "с помощью ИИ" in TestClient(app).get("/daydzhest").text


@pytest.mark.parametrize("texts,status", [(["один"], 200), ([], 401)])
def test_digest_survives_bad_model_answer(conn, monkeypatch, texts, status):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    seed_day(conn)
    assert digest.run(conn, claude([], texts, status), EVENING)["digest"] == 1
    item = digest.load(conn, "ru")
    assert not item["ai"] and len(item["items"]) == 4 and all(i["text"] == "" for i in item["items"])


def test_no_digest_on_a_quiet_day(conn):
    seed_day(conn, count=2)
    assert digest.run(conn, claude([], []), EVENING) == {"digest": 0, "digest_telegram": 0}


def test_by_default_headlines_only_and_site_only(conn, monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(config, "DIGEST_AI", False)
    monkeypatch.setattr(config, "DIGEST_TELEGRAM", False)
    seed_day(conn)
    sent = []
    assert digest.run(conn, claude(sent, ["x"] * 4), EVENING) == {"digest": 1, "digest_telegram": 0}
    assert sent == [] and not digest.load(conn, "ru")["ai"]      # ни Claude, ни Telegram не вызываются
