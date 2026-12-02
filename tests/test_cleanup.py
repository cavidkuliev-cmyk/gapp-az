"""Лишние элементы в тексте статей и повторы фото, найденные на источниках 02.12.2026."""
from gapp import collector, scrape, web
from gapp.textutil import clean_paragraphs, is_junk_paragraph

from test_body import PARA, client_for, conn, item, rss  # noqa: F401  (фикстура conn)

TEXT = "Министр сообщил, что работы на станции продолжаются и будут завершены к весне."


def test_junk_lines_from_real_sources():
    junk = [
        "Сообщение Картина Айвазовского продана в Лондоне появились сначала на Зеркало.az.",  # Зеркало
        "Azerbaijan’s and United States’ flags flying side by side. https://t.co/3vhL9oc4sI",  # Media.az, твит
        "— Hikmet Hajiyev (@HikmetHajiyev) December 2, 2026",
        "Hər gün yeni vakansiyalar - AzVak.az-da",                                             # Marja.az
        "İş elanları - azvak.az",
        "© \"Report\"",
        "Фото: Oxu.az",
        "Читайте также: В Баку открыли новую станцию",
        "Həmçinin oxuyun: Bakıda yeni stansiya açıldı",
        "Подписывайтесь на наш Telegram-канал",
        "Oxu.az-ın Telegram kanalına abunə olun",
        "Реклама",
        "Подписывайтесь на наш канал в WhatsApp, и будьте в курсе главных новостей!",    # Trend
        "Информационная поддержка — Trend.Az, Day.Az, Milli.Az",
        "Автор: Тофик Аббасов, главный редактор Day.Az",                                  # Day.az
        "İnformasiya dəstəyi - Trend.Az, Day.Az, Milli.Az",                               # Milli.az
        "***",                                                                            # APA
    ]
    for line in junk:
        assert is_junk_paragraph(line), line
    keep = [TEXT, "Как сообщает Vesti.az со ссылкой на АПА, об этом говорится в сообщении.",
            "Об этом сообщает Report.az.", "Qoç", "В ГУР напомнили о мосте через реку Туманную. (DW)"]
    for line in keep:
        assert not is_junk_paragraph(line), line


def test_author_and_tail_words_removed():
    # Зеркало: «Автор» и имя отдельными строками; SİA: имя автора или рубрика после текста.
    assert clean_paragraphs([TEXT, "Автор", "Заур Нурмамедов", TEXT + " Ещё."]) == [TEXT, TEXT + " Ещё."]
    assert clean_paragraphs([TEXT, TEXT + " Ещё.", "Mətləb"]) == [TEXT, TEXT + " Ещё."]
    assert clean_paragraphs([TEXT, TEXT + " Ещё.", "Əli Babayev"]) == [TEXT, TEXT + " Ещё."]
    # Короткие подзаголовки внутри текста (гороскоп: «Qoç», «Buğa») остаются.
    assert clean_paragraphs(["Qoç", TEXT, "Buğa", TEXT + " Ещё."]) == ["Qoç", TEXT, "Buğa", TEXT + " Ещё."]


def test_repeated_title_dropped():
    assert clean_paragraphs(["Россия атаковала «Киевстар»", TEXT], "Россия атаковала «Киевстар».") == [TEXT]


def test_feed_body_drops_wordpress_footer():
    raw = (f"<p>{PARA * 2}</p><p>{PARA * 2} Второй.</p><p>Автор</p><p>Заур Нурмамедов</p>"
           "<p>Сообщение Заголовок появились сначала на Зеркало.az.</p>")
    body = scrape.feed_body(raw)
    assert "появились сначала" not in body and "Нурмамедов" not in body and body.count("\n") == 1


def test_same_photo_in_different_sizes_shown_once():
    # Media.az: large и aspect; Axar.az: оригинал, /250/ и /660x390/; Marja.az: thumbnail и cover; Oxu.az: :640.
    cases = [
        ["https://media.az/storage/photos/thumbs/large/8ocHBzq.webp",
         "https://media.az/storage/photos/thumbs/aspect/8ocHBzq.webp"],
        ["https://axar.az/media/2021/11/25/edv.jpg", "https://axar.az/media/2021/11/25/250/edv.jpg",
         "https://axar.az/media/2021/11/25/660x390/edv.jpg"],
        ["https://marja.az/storage/thumbnail/thumbnail/cdn/2026/dekabr/02/azza.webp",
         "https://marja.az/storage/thumbnail/cover/cdn/2026/dekabr/02/azza.webp"],
        ["https://news.day.az/media/2026/12/01/azerbaijan_usa_business.jpg",                 # Day.az
         "https://news.day.az/media/2026/12/01/800x550/azerbaijan_usa_business.jpg"],
        ["https://ru.trend.az/media/2026/12/02/vahid_eziz_18.jpg",                          # Trend, галерея
         "https://ru.trend.az/media/2026/12/02/gallery_thumbs/vahid_eziz_18.jpg"],
        ["https://images.oxu.az/2026/12/02/pcbz:640.jpg", "https://images.oxu.az/2026/12/02/pcbz.jpg"],
    ]
    for urls in cases:
        assert len(scrape.dedupe_images([{"type": "image", "url": u} for u in urls])) == 1, urls
    # Разные фото и одно имя файла в разные дни не склеиваются.
    other = [{"type": "image", "url": "https://axar.az/media/2021/11/25/edv.jpg"},
             {"type": "image", "url": "https://axar.az/media/2026/12/02/edv.jpg"},
             {"type": "image", "url": "https://axar.az/media/2021/11/25/metro.jpg"}]
    assert len(scrape.dedupe_images(other)) == 3
    # На странице новости уже сохранённое фото в двух размерах выводится один раз.
    media = [{"type": "image", "url": u} for u in cases[0]]
    assert [b["kind"] for b in web.full_blocks(f"{PARA}\n{PARA}\n{PARA}", media)].count("image") == 1


def test_ads_author_photos_and_layout_images_are_not_media():
    for url in ("https://media.az/images/bnrs/v-300x250-new.jpeg",
                "https://vesti.az/storage/authors/535ccfd584ec04a.jpg",
                "https://axar.az/assets/images/f.png"):
        assert scrape.is_junk_media(url), url
    assert not scrape.is_junk_media("https://vesti.az/storage/news/2026/december/02/big/1ee0a6be.webp")


NEWS_CARDS = "".join(f'<div class="item"><img src="/media/2026/12/0{n}/card{n}.jpg"><h3>Новость {n}</h3></div>'
                     for n in range(1, 6))
CARDS_PAGE = f"""<html><body><main><div class="news-page">
<div class="photo"><img src="/media/2026/12/02/main.jpg"></div>
<div class="text"><p>{PARA}</p><p>{PARA} Два.</p><p>{PARA} Три.</p></div>
<div class="list">{NEWS_CARDS}</div></div></main></body></html>"""


def test_news_cards_after_text_are_not_media():
    # Axar.az, Marja.az: после текста статьи лента из 10+ карточек других новостей.
    _, media = scrape.article_content(CARDS_PAGE, "https://axar.az/news/1")
    assert [m["url"] for m in media] == ["https://axar.az/media/2026/12/02/main.jpg"]


def test_refetch_keeps_old_text_when_page_fails(conn):  # noqa: F811
    feed = {"https://s.az/rss": rss(item(1, "В Баку открыли новую станцию метро"))}
    collector.collect_once(conn, client_for(feed, []))
    conn.execute("UPDATE articles SET body = 'старый текст', body_status = 'page'")
    conn.commit()
    from gapp import refetch_bodies
    refetch_bodies.main([])
    assert conn.execute("SELECT body_status FROM articles").fetchone()[0] == ""
    hits = []
    collector.collect_once(conn, client_for(feed, hits))  # страница статьи теперь отвечает 404
    assert "https://s.az/news/1" in hits
    row = conn.execute("SELECT body, body_status FROM articles").fetchone()
    assert (row["body"], row["body_status"]) == ("старый текст", "page")
