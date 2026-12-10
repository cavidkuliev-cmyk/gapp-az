"""Фото автора и копия фото для соцсетей, найденные 10.12.2026 (Trend, 1news.az)."""
from gapp import scrape

BODY = "<p>" + "БАКУ/Trend/ Президент Азербайджана направил поздравительное письмо коллеге. " * 5 + "</p>"
TREND = f"""<html><head><meta property="og:image" content="https://ru.trend.az/media/2023/09/23/lead.jpg"></head>
<body><div class="news-page"><div class="top"><img src="/media/2023/09/23/lead.jpg"><span>Фото: Пресс-служба</span>
<div class="person"><img src="/media/2026/10/16/alamda_nasib_photo.jpg" alt="Алямда Насиб"><h6>Алямда Насиб</h6>
<a href="/authors/alamda_nasib/">Все материалы</a></div></div>
<div class="text">{BODY}<img src="/media/2026/12/10/inner.jpg" alt="Фото"></div></div></body></html>"""
URL = "https://ru.trend.az/azerbaijan/politics/4256226.html"
CLEAN = ["https://ru.trend.az/media/2023/09/23/lead.jpg", "https://ru.trend.az/media/2026/12/10/inner.jpg"]


def urls(html):
    return [m["url"] for m in scrape.article_content(html, URL)[1]]


def test_trend_author_photo_dropped():
    assert urls(TREND) == CLEAN


def test_author_photo_by_meta_author_name():
    html = TREND.replace('<a href="/authors/alamda_nasib/">Все материалы</a>', "").replace(
        "<head>", '<head><meta name="author" content="Алямда Насиб">')
    assert urls(html) == CLEAN


def test_author_photo_by_block_class():
    html = (TREND.replace('class="person"', 'class="article-author"').replace(' alt="Алямда Насиб"', "")
            .replace('<a href="/authors/alamda_nasib/">Все материалы</a>', "").replace("alamda_nasib_photo", "x1"))
    assert urls(html) == CLEAN


def test_sharing_copy_shown_once():
    base = "https://1news.az/images/2026/12/08/20261208133056999/"
    items = [{"type": "image", "url": base + "thumbsharing.jpg?2026-12-08+13%3A41%3A48"},
             {"type": "image", "url": base + "thumb.jpg"}]
    assert scrape.dedupe_images(items) == [{"type": "image", "url": base + "thumb.jpg"}]
