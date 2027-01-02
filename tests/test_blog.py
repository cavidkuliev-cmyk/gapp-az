"""Блоги (/blog/avto): чтение лент, пересказы и переводы пресс-релизов через Claude API, без настоящих запросов."""
from datetime import timedelta

import httpx
from fastapi.testclient import TestClient

from gapp import blog, config
from test_recap import NOW, api_error, conn, fake  # noqa: F401  (conn: фикстура)

PUB = (NOW - timedelta(hours=2)).strftime("%a, %d %b %Y %H:%M:%S +0000")
OLD = (NOW - timedelta(days=5)).strftime("%a, %d %b %Y %H:%M:%S +0000")
LONG = "<p>" + "The new Corolla gets a hybrid engine with 196 horsepower and a bigger screen. " * 12 + "</p>"

MAGAZINE_RSS = f"""<?xml version="1.0"?><rss version="2.0"><channel><title>Mag</title>
<item><title>Mazda's Smallest SUV Could Return With Hybrid Power</title><link>https://mag.example/cx3</link>
<pubDate>{PUB}</pubDate><description>Short teaser.</description></item>
<item><title>Old news</title><link>https://mag.example/old</link><pubDate>{OLD}</pubDate></item>
</channel></rss>"""
PRESS_RSS = f"""<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>Press</title>
<item><title>2027 Toyota Corolla Hybrid Debuts</title><link>https://press.example/corolla</link><pubDate>{PUB}</pubDate>
<content:encoded><![CDATA[<img src="https://press.example/img/corolla-front.jpg">{LONG}]]></content:encoded></item>
</channel></rss>"""
ARTICLE_PAGE = ("<html><body><article><h1>Mazda CX-3</h1>"
                + '<img src="https://mag.example/images/cx3-front-1600.jpg" width="1600" height="900">'
                + "<p>Mazda is preparing a new small crossover with hybrid power for Europe and Japan in 2027.</p>" * 3
                + '<iframe src="https://www.youtube.com/embed/abcdefghijk"></iframe>'
                + '<img src="https://mag.example/images/cx3-rear-1600.jpg" width="1600" height="900">'
                + "<p>Mazda is preparing a new small crossover with hybrid power for Europe and Japan in 2027.</p>" * 3
                + "</article></body></html>")

RETELL = ("HEADLINE_RU: Mazda может вернуть компактный кроссовер CX-3 с гибридом\n"
          "TEXT_RU: Mazda готовит новое поколение самого маленького кроссовера марки. По данным издания, машина "
          "получит гибридную установку и выйдет в Европе и Японии в 2027 году. Подробности о мощности пока не "
          "раскрываются, но платформа будет общей с Mazda2.\n"
          "HEADLINE_AZ: Mazda kompakt CX-3 krossoverini hibrid mühərriklə qaytara bilər\n"
          "TEXT_AZ: Mazda markanın ən kiçik krossoverinin yeni nəslini hazırlayır. Avtomobil hibrid qurğu alacaq və "
          "2027-ci ildə Avropa və Yaponiyada satışa çıxacaq. Gücü barədə hələ məlumat verilmir, platforma isə "
          "Mazda2 ilə ortaq olacaq.")
PRESS = ("HEADLINE_RU: Дебют Toyota Corolla Hybrid 2027 года\n"
         "TEXT_RU:\nНовая Corolla получила гибридную установку мощностью 196 л.с. и увеличенный экран "
         "мультимедийной системы.\n\nПродажи в США начнутся весной 2027 года, цены объявят ближе к старту продаж. "
         "Компания также обновила системы помощи водителю.\n"
         "HEADLINE_AZ: 2027 Toyota Corolla Hybrid təqdim olundu\n"
         "TEXT_AZ:\nYeni Corolla 196 a.g. gücündə hibrid qurğu və daha böyük multimedia ekranı alıb.\n\n"
         "ABŞ-da satışlar 2027-ci ilin yazında başlayacaq, qiymətlər satış ərəfəsində açıqlanacaq. Şirkət sürücüyə "
         "kömək sistemlərini də yeniləyib.")
SOURCES = [{"blog": "avto", "kind": "retell", "name": "Mag", "feed": "https://mag.example/rss"},
           {"blog": "avto", "kind": "press", "name": "Toyota", "feed": "https://press.example/feed"}]


class FakeHttp:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, **kw):
        self.calls.append(url)
        if url not in self.pages:
            return httpx.Response(404, request=httpx.Request("GET", url))
        return httpx.Response(200, content=self.pages[url].encode(), request=httpx.Request("GET", url))


class AllowAll:
    def allowed(self, url):
        return True


def http():
    return FakeHttp({"https://mag.example/rss": MAGAZINE_RSS, "https://press.example/feed": PRESS_RSS,
                     "https://mag.example/cx3": ARTICLE_PAGE})


def setup(conn, monkeypatch, limit=10):
    monkeypatch.setattr(config, "BLOG_ON", True)
    monkeypatch.setattr(config, "BLOG_PER_PASS", limit)
    monkeypatch.setattr(config, "BLOG_HOURLY_LIMIT", limit)
    monkeypatch.setattr(blog, "load_sources", lambda path=None: SOURCES)
    monkeypatch.setattr(blog.time, "sleep", lambda s: None)


class Replies:
    """Ответ по виду материала: пресс-релиз или пересказ."""
    def __init__(self):
        self.calls = []

    def create(self, **kw):
        from types import SimpleNamespace
        self.calls.append(kw)
        text = PRESS if "Carmaker:" in kw["messages"][0]["content"] else RETELL
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


def test_poll_retell_and_press_pages(conn, monkeypatch):
    setup(conn, monkeypatch)
    web_http, client = http(), None
    from types import SimpleNamespace
    client = SimpleNamespace(messages=Replies())
    stats = blog.run(conn, web_http, NOW, client, robots=AllowAll())
    assert stats == {"blog": 2, "blog_skipped": 0, "blog_found": 2}      # старая статья не берётся
    calls = client.messages.calls
    assert "Carmaker: Toyota" in calls[0]["messages"][0]["content"]       # пресс-релизы первыми
    assert calls[0]["model"] == "claude-haiku-5-5" and "in full" in calls[0]["system"]
    assert "Magazine: Mag" in calls[1]["messages"][0]["content"] and "not a translation" in calls[1]["system"]
    # В ленте журнала только анонс: модель получила текст со страницы статьи.
    assert "small crossover with hybrid power" in calls[1]["messages"][0]["content"]
    press = conn.execute("SELECT * FROM blog_posts WHERE kind = 'press'").fetchone()
    retell = conn.execute("SELECT * FROM blog_posts WHERE kind = 'retell' AND status = 'ok'").fetchone()
    assert press["image"] == "https://press.example/img/corolla-front.jpg"
    # Фото и видео оригинала пересказа: только адреса, главное фото первым.
    assert retell["image"] == "https://mag.example/images/cx3-front-1600.jpg" and retell["media_done"] == 1
    assert "cx3-rear-1600.jpg" in retell["media"] and "youtube.com/embed/abcdefghijk" in retell["media"]
    assert press["text_ru"].count("\n") == 1 and "\n" not in retell["text_ru"]
    assert retell["slug_ru"].startswith("mazda-mozhet") and retell["slug_az"].startswith("mazda-kompakt")
    # Второй обход: ленты ещё не пора читать, новых материалов нет, денег не тратим.
    assert blog.run(conn, web_http, NOW, client, robots=AllowAll()) == {"blog": 0, "blog_skipped": 0}

    from gapp.web import app, blog_path
    web = TestClient(app)
    home = web.get("/blog/avto").text
    assert "Автоблог" in home and "Mazda может вернуть" in home and "Пресс-релиз" in home
    assert "Mazda kompakt CX-3" in web.get("/az/blog/avto").text
    page = web.get(blog_path(retell, "ru")).text
    assert "Пересказ материала Mag" in page and "https://mag.example/cx3" in page and "BlogPosting" in page
    assert page.count("cx3-front-1600.jpg") >= 2 and "cx3-rear-1600.jpg" in page and "youtube.com/embed/abcdefghijk" in page
    assert "Фото: Mag" in page
    monkeypatch.setattr(config, "BLOG_MEDIA", False)          # выключатель: у пересказа фото и видео пропадают
    off = web.get(blog_path(retell, "ru")).text
    assert "cx3-rear-1600.jpg" not in off and "youtube.com/embed" not in off and "cx3-front" not in off
    assert "corolla-front.jpg" in web.get(blog_path(press, "ru")).text       # у пресс-релиза остаются
    monkeypatch.setattr(config, "BLOG_MEDIA", True)
    assert 'hreflang="az"' in page and blog_path(retell, "az") in page
    press_page = web.get(blog_path(press, "az")).text
    assert "Toyota press-relizi" in press_page and "corolla-front.jpg" in press_page and press_page.count("<p>") >= 2
    assert web.get(f"/blog/avto/wrong-{retell['id']}", follow_redirects=False).status_code == 301
    assert web.get("/blog/nothing").status_code == 404 and web.get("/blog/avto/x-999").status_code == 404
    assert web.get("/blog", follow_redirects=False).headers["location"] == "/blog/avto"
    assert blog_path(press, "az") in web.get("/sitemap.xml").text
    assert 'href="/blog/avto"' in web.get("/").text and 'href="/az/blog/avto"' in web.get("/az").text
    conn.execute("UPDATE blog_posts SET hidden = 1 WHERE id = ?", (retell["id"],))
    conn.commit()
    assert web.get(blog_path(retell, "ru")).status_code == 404


def test_dup_skip_and_bad_answers(conn, monkeypatch):
    setup(conn, monkeypatch)
    assert blog.run(conn, http(), NOW, fake(reply="DUPLICATE"), robots=AllowAll())["blog_skipped"] == 2
    assert {r["status"] for r in conn.execute("SELECT status FROM blog_posts WHERE status != 'old'")} == {"dup"}
    assert blog.parse("SKIP", "retell") == ("skip", {})
    assert blog.parse(RETELL.replace("Yeni", "x").split("HEADLINE_AZ")[0], "retell")[0] == "failed"   # нет az
    cyr_az = RETELL.split("HEADLINE_AZ")[0] + "HEADLINE_AZ: Заголовок по-русски вместо азербайджанского\nTEXT_AZ: " + \
        RETELL.split("TEXT_RU: ")[1].split("\n")[0]
    assert blog.parse(cyr_az, "retell")[0] == "failed"
    assert blog.parse(RETELL, "retell")[0] == "ok" and blog.parse(PRESS, "press")[0] == "ok"


def test_limits_key_and_errors(conn, monkeypatch):
    setup(conn, monkeypatch, limit=1)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    assert blog.run(conn, http(), NOW, fake(reply=RETELL)) == {"blog": 0, "blog_skipped": 0}
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    client = fake(error=api_error(blog.anthropic.RateLimitError, 429))
    assert blog.run(conn, http(), NOW, client, robots=AllowAll())["blog"] == 0
    assert conn.execute("SELECT COUNT(*) FROM blog_posts WHERE status = ''").fetchone()[0] == 2   # ждут следующего раза
    from types import SimpleNamespace
    client = SimpleNamespace(messages=Replies())
    assert blog.run(conn, http(), NOW, client, robots=AllowAll())["blog"] == 1     # за обход только одна
    assert blog.run(conn, http(), NOW, client, robots=AllowAll())["blog"] == 0     # часовой предел
    assert blog.run(conn, http(), NOW + timedelta(hours=1, minutes=1), client, robots=AllowAll())["blog"] == 1


def test_robots_forbids_page_and_no_text_means_failed(conn, monkeypatch):
    setup(conn, monkeypatch)
    monkeypatch.setattr(blog, "load_sources", lambda path=None: SOURCES[:1])

    class DenyAll:
        def allowed(self, url):
            return False
    web_http = http()
    assert blog.run(conn, web_http, NOW, fake(reply=RETELL), robots=DenyAll()) == \
        {"blog": 0, "blog_skipped": 1, "blog_found": 1}
    assert "https://mag.example/cx3" not in web_http.calls


def test_sources_file_is_valid():
    sources = blog.load_sources()
    assert {s["kind"] for s in sources} == {"retell", "press"} and len(sources) >= 10
    assert all(s["blog"] in config.BLOGS and s["feed"].startswith("https://") for s in sources)


def test_dockerfile_copies_sources_file():
    """Без blogs.yaml в образе сборщик видит 0 источников и блог стоит пустым."""
    from pathlib import Path
    dockerfile = (Path(__file__).resolve().parent.parent / "Dockerfile").read_text()
    assert any(line.startswith("COPY") and "blogs.yaml" in line for line in dockerfile.splitlines())


def test_backfill_media_for_old_posts(conn, monkeypatch):
    setup(conn, monkeypatch)
    conn.execute("INSERT INTO blog_posts(blog, kind, source, url, published_at, status, title_ru, text_ru, slug_ru, "
                 "title_az, text_az, slug_az, created_at, done_at) VALUES('avto', 'retell', 'Mag', 'https://mag.example/cx3', "
                 "?, 'ok', 'Т', 'Текст', 't', 'T', 'Mətn', 't', ?, ?)", (blog.iso(NOW), blog.iso(NOW), blog.iso(NOW)))
    conn.commit()
    assert blog.backfill_media(conn, http(), AllowAll(), 2) == 1
    row = conn.execute("SELECT * FROM blog_posts").fetchone()
    assert row["media_done"] == 1 and row["image"].endswith("cx3-front-1600.jpg") and "youtube" in row["media"]
    assert blog.backfill_media(conn, http(), AllowAll(), 2) == 0          # второй раз не ходим


def test_size_prefix_copies_are_one_photo():
    """Carscoops отдаёт одно фото как l-intro-… и intro-…: показываем один раз, крупное."""
    from gapp import scrape
    base = "https://www.carscoops.com/img/gallery/jaos/"
    items = [{"type": "image", "url": base + "intro-1798573405.jpg"},
             {"type": "image", "url": base + "l-intro-1798573405.jpg"},
             {"type": "image", "url": base + "a-pair-of-toyotas-1798573407.jpg"}]
    assert [m["url"] for m in scrape.dedupe_images(items)] == [base + "l-intro-1798573405.jpg",
                                                                base + "a-pair-of-toyotas-1798573407.jpg"]


CYBER_RSS = f"""<?xml version="1.0"?><rss version="2.0"><channel><title>Lab</title>
<item><title>Вымогатели атаковали больницу</title><link>https://lab.example/news/1</link><pubDate>{PUB}</pubDate>
<description>{"Группировка заявила об атаке на сеть больниц и требует выкуп в биткоинах. " * 10}</description></item>
</channel></rss>"""
CYBER = ("HEADLINE_RU: Группировка вымогателей заявила об атаке на сеть больниц\n"
         "TEXT_RU: Хакерская группировка заявила, что атаковала сеть больниц и требует выкуп. Сами больницы атаку "
         "пока не подтвердили. По словам злоумышленников, они получили доступ к внутренним системам. Пациентам "
         "советуют следить за сообщениями клиник и не открывать подозрительные письма.\n"
         "HEADLINE_AZ: Fidyə proqramı qrupu xəstəxanalar şəbəkəsinə hücum etdiyini bildirib\n"
         "TEXT_AZ: Haker qrupu xəstəxanalar şəbəkəsinə hücum etdiyini və fidyə tələb etdiyini bildirib. "
         "Xəstəxanalar hücumu hələ təsdiqləməyib. Hücumçuların sözlərinə görə, onlar daxili sistemlərə giriş əldə "
         "ediblər. Pasiyentlərə klinikaların açıqlamalarını izləmək və şübhəli məktubları açmamaq tövsiyə olunur.")


def test_cyber_blog_russian_source(conn, monkeypatch):
    setup(conn, monkeypatch)
    monkeypatch.setattr(blog, "load_sources", lambda path=None: [
        {"blog": "kiber", "kind": "retell", "name": "Lab", "feed": "https://lab.example/rss", "lang": "ru"}])
    monkeypatch.setattr(config, "BLOG_MEDIA", False)
    client = fake(reply=CYBER)
    assert blog.run(conn, FakeHttp({"https://lab.example/rss": CYBER_RSS}), NOW, client, robots=AllowAll())["blog"] == 1
    system = client.messages.calls[0]["system"]
    assert "cybersecurity" in system and "article in Russian" in system and "not a copy" in system
    assert "exploit code" in system and "their claim" in system and "private individuals" in system
    assert "Outlet: Lab" in client.messages.calls[0]["messages"][0]["content"]
    post = conn.execute("SELECT * FROM blog_posts").fetchone()
    assert post["lang"] == "ru" and post["blog"] == "kiber" and post["status"] == "ok"

    from gapp.web import app, blog_path
    web = TestClient(app)
    home = web.get("/blog/kiber").text
    assert "Кибербезопасность" in home and "заявила об атаке" in home
    page = web.get(blog_path(post, "ru")).text
    assert "Читать оригинал на сайте Lab (на русском)" in page and "по материалу зарубежного издания" in page
    assert 'class="on" aria-current="page">Кибербезопасность' in page and 'class="on" aria-current="page">Автоблог' not in page
    assert "Orijinalı Lab saytında oxu (rus dilində)" in web.get(blog_path(post, "az")).text
    front = web.get("/").text
    assert 'href="/blog/avto"' in front and 'href="/blog/kiber"' in front and 'href="/az/blog/kiber"' in web.get("/az").text


def test_cyber_sources_in_file():
    kiber = [s for s in blog.load_sources() if s["blog"] == "kiber"]
    assert len(kiber) == 10 and {s["lang"] for s in kiber} == {"en", "ru"}
    assert not any(bad in s["feed"] for s in kiber for bad in ("darkwebinformer", "ransomware.live", "bleepingcomputer"))


def test_author_photos_are_junk():
    """Road & Track и Car and Driver кладут фото автора в /rover/profile_photos/: это не фото статьи."""
    from gapp import scrape
    assert scrape.is_junk_media("https://hips.hearstapps.com/rover/profile_photos/c699fee6-b1d9_1661780619.file?fill=1:1&resize=120:*")
    assert scrape.is_junk_media("https://site.example/img/headshots/john-doe.jpg")
    assert not scrape.is_junk_media("https://hips.hearstapps.com/hmg-prod/images/dwburnett-pevoty-tesla-web-2-4-67291b5f865a7.jpg")
    assert not scrape.is_junk_media("https://www.carscoops.com/img/gallery/jaos/l-intro-1798573405.jpg")
