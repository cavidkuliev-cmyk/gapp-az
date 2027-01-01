"""Свои пересказы сюжетов через Claude API (без настоящих запросов)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from gapp import config, db, recap
from gapp.collector import ingest

NOW = datetime.now(timezone.utc)
TEXT = ("Президент Азербайджана провёл встречу с делегацией в Баку. Стороны обсудили транспортные проекты и "
        "энергетику. Одни издания пишут о трёх подписанных документах, другие о двух.")


class FakeMessages:
    def __init__(self, reply=TEXT, error=None, stop="end_turn"):
        self.reply, self.error, self.stop, self.calls = reply, error, stop, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(stop_reason=self.stop, content=[
            SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=self.reply)])


def fake(**kw):
    return SimpleNamespace(messages=FakeMessages(**kw))


def api_error(cls, status):
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("ошибка", response=httpx.Response(status, request=req), body=None)


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(config, "RECAP_ON", True)
    c = db.connect()
    for n in range(1, 6):
        c.execute("INSERT INTO sources(id, name, site) VALUES(?, ?, ?)", (n, f"Издание {n}", f"https://s{n}.az"))
    c.execute("INSERT INTO sources(id, name, site, lang) VALUES(9, 'Nəşr', 'https://az.az', 'az')")
    c.execute("INSERT INTO sources(id, name, site, lang) VALUES(8, 'Nəşr 2', 'https://az2.az', 'az')")
    c.commit()
    yield c
    c.close()


def add(conn, source, title, hours_ago=1, summary="Анонс события"):
    ingest(conn, source, {"title": title, "url": f"https://s{source}.az/{abs(hash((title, hours_ago, source)))}",
                          "summary": summary, "image": "", "rubric": "politika",
                          "published_at": NOW - timedelta(hours=hours_ago)}, NOW)
    conn.commit()


def story(conn, title_part):
    return conn.execute("SELECT * FROM stories WHERE title LIKE ?", (f"%{title_part}%",)).fetchone()


def test_only_multi_source_stories_get_a_recap(conn):
    add(conn, 1, "Президент принял делегацию из Турции в Баку")
    add(conn, 2, "Президент принял делегацию из Турции в Баку сегодня")
    add(conn, 3, "В Гяндже прошёл фестиваль гранатов")
    client = fake()
    assert recap.run(conn, NOW, client) == {"recap": 1, "recap_failed": 0}
    s = story(conn, "делегацию")
    assert s["source_count"] == 2 and s["recap"] == TEXT and s["recap_sources"] == 2
    assert story(conn, "Гяндже")["recap"] == ""
    call = client.messages.calls[0]
    assert call["model"] == "claude-haiku-5-5" and call["output_config"] == {"effort": "low"}
    assert "Издание 1" in call["messages"][0]["content"] and "Издание 2" in call["messages"][0]["content"]
    assert call["system"].startswith("Ты редактор")
    # Второй обход ничего не пишет: текст сохранён, повторно не платим.
    assert recap.run(conn, NOW, client) == {"recap": 0, "recap_failed": 0}
    assert len(client.messages.calls) == 1


def test_az_story_gets_az_prompt(conn):
    add(conn, 9, "Prezident Türkiyə nümayəndə heyətini qəbul edib")
    add(conn, 8, "Prezident Türkiyə nümayəndə heyətini qəbul edib - Bakıda")
    client = fake(reply="Prezident Bakıda Türkiyə nümayəndə heyəti ilə görüşüb. Tərəflər nəqliyyat və enerji "
                        "layihələrini müzakirə ediblər.")
    assert recap.run(conn, NOW, client)["recap"] == 1
    assert client.messages.calls[0]["system"].startswith("Sən Gapp.az")


def test_off_without_key_and_daily_cap(conn, monkeypatch):
    topics = ["Землетрясение в Шамахы", "Футбольный клуб Карабах выиграл", "Курс маната к доллару сохранён",
              "В Гяндже открыли новый мост"]
    for t in topics:
        add(conn, 1, f"{t} сегодня утром")
        add(conn, 2, f"{t} сегодня утром: подробности")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    client = fake()
    assert recap.run(conn, NOW, client) == {"recap": 0, "recap_failed": 0} and not client.messages.calls
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(config, "RECAP_DAILY_LIMIT", 3)
    assert recap.run(conn, NOW, client)["recap"] == 3
    assert recap.run(conn, NOW, client)["recap"] == 0               # лимит суток исчерпан
    assert recap.run(conn, NOW + timedelta(hours=25), client)["recap"] == 1


def test_api_errors_do_not_mark_stories(conn):
    add(conn, 1, "Президент принял делегацию из Турции в Баку")
    add(conn, 2, "Президент принял делегацию из Турции в Баку сегодня")
    for err in (api_error(anthropic.AuthenticationError, 401), api_error(anthropic.BadRequestError, 400),
                api_error(anthropic.InternalServerError, 529)):
        assert recap.run(conn, NOW, fake(error=err)) == {"recap": 0, "recap_failed": 0}
    assert story(conn, "делегацию")["recap_at"] == ""                 # попробуем снова в следующий обход
    # Отказ модели помечает сюжет, чтобы не платить за него бесконечно.
    assert recap.run(conn, NOW, fake(stop="refusal"))["recap_failed"] == 1
    assert story(conn, "делегацию")["recap_at"] != ""


def test_recap_refreshed_when_sources_double(conn):
    add(conn, 1, "Президент принял делегацию из Турции в Баку")
    add(conn, 2, "Президент принял делегацию из Турции в Баку сегодня")
    assert recap.run(conn, NOW, fake())["recap"] == 1
    add(conn, 3, "Президент принял делегацию из Турции в Баку днём")
    assert recap.run(conn, NOW, fake())["recap"] == 0                 # 3 из 2: ещё не вдвое
    add(conn, 4, "Президент принял делегацию из Турции в Баку вечером")
    assert story(conn, "делегацию")["source_count"] == 4
    assert recap.run(conn, NOW, fake(reply=TEXT + " Подробности уточняются."))["recap"] == 1
    assert story(conn, "делегацию")["recap_sources"] == 4


def test_story_page_shows_recap_and_uses_it_for_description(conn):
    from gapp.web import app, story_path
    add(conn, 1, "Президент принял делегацию из Турции в Баку")
    add(conn, 2, "Президент принял делегацию из Турции в Баку сегодня")
    s = story(conn, "делегацию")
    web = TestClient(app)
    page = web.get(story_path(s)).text
    assert 'class="recap"' not in page
    recap.run(conn, NOW, fake())
    page = web.get(story_path(s)).text
    assert 'class="recap"' in page and "Кратко" in page and "Пересказ Gapp.az · 2 источника" in page
    assert TEXT in page
    desc = page.split('<meta name="description" content="')[1].split('"')[0]
    assert desc.startswith("Президент Азербайджана провёл встречу") and len(desc) <= 160 and desc.endswith("…")


def test_clean_trims_long_text():
    long = "Первое предложение о событии. " * 60
    out = recap.clean(f"«{long}»")
    assert len(out) <= recap.TEXT_LIMIT and out.endswith(".") and not out.startswith("«")


def test_clean_drops_model_notes_and_markdown():
    raw = ("Prezident **Tramp** Zelenski ilə danışıb. Söhbət 50 dəqiqə çəkib. --- **Qeyd:** Materiallar arasında "
           "fərq yoxdur: hər iki nəşr eyni mətni əks etdirir.")
    assert recap.clean(raw) == "Prezident Tramp Zelenski ilə danışıb. Söhbət 50 dəqiqə çəkib."
    assert recap.clean(TEXT + "\n\nПримечание: издания не расходятся.") == TEXT


def test_stored_bad_recap_is_cleaned_without_new_request(conn, monkeypatch):
    add(conn, 1, "Президент принял делегацию из Турции в Баку")
    add(conn, 2, "Президент принял делегацию из Турции в Баку сегодня")
    assert recap.run(conn, NOW, fake())["recap"] == 1
    conn.execute("UPDATE stories SET recap = ? ", (TEXT + " --- **Qeyd:** fərq yoxdur.",))
    conn.commit()
    monkeypatch.setattr(recap, "_rechecked", False)
    client = fake()
    recap.run(conn, NOW, client)
    assert story(conn, "делегацию")["recap"] == TEXT and not client.messages.calls


def test_clean_drops_remarks_about_the_sources():
    raw = (TEXT + " Day.az и Trend сообщают только о факте подписания ряда документов, без подробностей; "
           "новость на момент публикации обновлялась.")
    assert recap.clean(raw) == TEXT
    keep = TEXT + " Министр выступил без подробностей о сроках."
    assert recap.clean(keep) == keep                     # о событии, а не об изданиях: оставляем


def test_prompt_asks_for_five_to_eight_sentences():
    assert "пять-восемь предложений" in recap.SYSTEM["ru"] and "что будет дальше" in recap.SYSTEM["ru"]
    assert "beş-səkkiz cümlə" in recap.SYSTEM["az"]
    long = ("Министр заявил о новом проекте. " * 35).strip()           # ~1100 знаков: длинный пересказ не режем
    assert recap.clean(long) == long


def test_old_short_recaps_of_big_stories_are_rewritten_only_when_queue_is_empty(conn, monkeypatch):
    for n in range(1, 5):
        add(conn, n, f"Президент принял делегацию из Турции в Баку {'днём вечером утром сегодня'.split()[n - 1]}")
    add(conn, 1, "В Гяндже открыли новый мост через Куру")
    add(conn, 2, "В Гяндже открыли новый мост через Куру сегодня")
    big, small = story(conn, "делегацию"), story(conn, "мост")
    assert big["source_count"] == 4 and small["source_count"] == 2
    # Пересказы прежней версии (recap_v = 0), написанные до обновления.
    conn.execute("UPDATE stories SET recap = 'Короткий старый пересказ о событии.', recap_at = ?, "
                 "recap_sources = source_count", (recap.iso(NOW),))
    conn.commit()
    add(conn, 3, "В Шамахы прошёл фестиваль ковров")
    add(conn, 4, "В Шамахы прошёл фестиваль ковров сегодня")
    client = fake()
    monkeypatch.setattr(config, "RECAP_PER_PASS", 1)
    assert recap.run(conn, NOW, client)["recap"] == 1                      # сначала новый сюжет
    assert story(conn, "ковров")["recap"] == TEXT and story(conn, "ковров")["recap_v"] == recap.VERSION
    assert story(conn, "делегацию")["recap_v"] == 0
    assert recap.run(conn, NOW, client)["recap"] == 1                      # очередь пуста: крупный старый
    assert story(conn, "делегацию")["recap"] == TEXT and story(conn, "делегацию")["recap_v"] == recap.VERSION
    assert recap.run(conn, NOW, client)["recap"] == 0                      # сюжет из 2 изданий не трогаем
    assert story(conn, "мост")["recap"].startswith("Короткий")


TITLED = ("ЗАГОЛОВОК: Президент Азербайджана обсудил с турецкой делегацией транспорт и энергетику\n"
          "ТЕКСТ: " + TEXT)


def test_own_headline_written_with_recap_and_shown_on_story_page(conn):
    from gapp.web import app, story_path
    add(conn, 1, "Президент принял делегацию из Турции в Баку")
    add(conn, 2, "Президент принял делегацию из Турции в Баку сегодня")
    client = fake(reply=TITLED)
    assert recap.run(conn, NOW, client)["recap"] == 1
    assert len(client.messages.calls) == 1                           # один запрос на заголовок и пересказ
    assert "ЗАГОЛОВОК:" in client.messages.calls[0]["system"]
    s = story(conn, "делегацию")
    own = "Президент Азербайджана обсудил с турецкой делегацией транспорт и энергетику"
    assert s["recap_title"] == own and s["recap"] == TEXT and s["title"] != own
    page = TestClient(app).get(story_path(s)).text
    assert f"<title>{own} | Gapp.az</title>" in page and f"<h1>{own}</h1>" in page
    import json
    assert f'"headline": {json.dumps(own)}' in page
    assert "Президент принял делегацию из Турции в Баку" in page     # заголовки изданий остаются в списке
    assert f"<news:title>{own}</news:title>" in TestClient(app).get("/news-sitemap.xml").text


def test_az_headline_and_fallbacks(conn, monkeypatch):
    add(conn, 9, "Prezident Türkiyə nümayəndə heyətini qəbul edib")
    add(conn, 8, "Prezident Türkiyə nümayəndə heyətini qəbul edib - Bakıda")
    az_text = ("Prezident Bakıda Türkiyə nümayəndə heyəti ilə görüşüb. Tərəflər nəqliyyat və enerji "
               "layihələrini müzakirə ediblər.")
    client = fake(reply="**BAŞLIQ:** «Prezident Bakıda Türkiyə heyəti ilə nəqliyyat və enerjini müzakirə edib.»\n"
                        "**MƏTN:** " + az_text)
    assert recap.run(conn, NOW, client)["recap"] == 1
    assert client.messages.calls[0]["system"].startswith("Sən Gapp.az") and "BAŞLIQ:" in client.messages.calls[0]["system"]
    s = story(conn, "heyətini")
    assert s["recap_title"] == "Prezident Bakıda Türkiyə heyəti ilə nəqliyyat və enerjini müzakirə edib"
    assert s["recap"] == az_text


def test_parse_rejects_bad_headlines():
    src = ["Президент принял делегацию из Турции в Баку"]
    assert recap.parse(TEXT, src) == ("", TEXT)                                  # без полей: только пересказ
    assert recap.parse("ЗАГОЛОВОК: Коротко\nТЕКСТ: " + TEXT, src) == ("", TEXT)  # слишком короткий
    assert recap.parse("ЗАГОЛОВОК: Президент принял делегацию из Турции в Баку.\nТЕКСТ: " + TEXT, src)[0] == ""
    title, text = recap.parse("ЗАГОЛОВОК: В Баку обсудили три соглашения с Турцией\nТЕКСТ: Первая часть.\n"
                              "Вторая часть текста.", src)
    assert title == "В Баку обсудили три соглашения с Турцией" and text == "Первая часть. Вторая часть текста."


def test_headline_off_switch_and_old_title_kept(conn, monkeypatch):
    add(conn, 1, "Президент принял делегацию из Турции в Баку")
    add(conn, 2, "Президент принял делегацию из Турции в Баку сегодня")
    assert recap.run(conn, NOW, fake(reply=TITLED))["recap"] == 1
    own = story(conn, "делегацию")["recap_title"]
    # Издания удвоились, новый ответ без заголовка: прежний свой заголовок не стираем.
    add(conn, 3, "Президент принял делегацию из Турции в Баку днём")
    add(conn, 4, "Президент принял делегацию из Турции в Баку вечером")
    assert recap.run(conn, NOW, fake(reply=TEXT + " Подробности уточняются."))["recap"] == 1
    assert story(conn, "делегацию")["recap_title"] == own
    monkeypatch.setattr(config, "RECAP_TITLE", False)
    client = fake(reply=TITLED)
    assert recap.write_one(client, recap.load_articles(conn, story(conn, "делегацию")["id"]), "ru") == ("", TEXT)
    assert "ЗАГОЛОВОК:" not in client.messages.calls[0]["system"]
