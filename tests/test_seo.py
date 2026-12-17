import json
import re

from fastapi.testclient import TestClient

from gapp.collector import ingest
from tests.test_app import conn, item  # noqa: F401


def _client(conn):  # noqa: F811
    ingest(conn, 1, item("Центробанк Азербайджана объявил курс маната на завтра", "https://a.az/1"))
    ingest(conn, 2, item("Центробанк объявил официальный курс маната на завтра", "https://b.az/9"))
    conn.commit()
    from gapp.web import app
    return TestClient(app)


def test_not_found_is_html_page(conn):  # noqa: F811
    client = _client(conn)
    for path in ("/net-takoy-stranicy", "/novost/abc", "/rubrika/unknown", "/?page=abc", "/?page=99999"):
        page = client.get(path)
        assert page.status_code == 404, path
        assert page.headers["content-type"].startswith("text/html"), path
        assert "Страница не найдена" in page.text and 'content="noindex, follow"' in page.text
        assert "/novost/tsentrobank" in page.text  # свежие новости, чтобы читатель не ушёл
    az = client.get("/az/yoxdur")
    assert az.status_code == 404 and "Səhifə tapılmadı" in az.text


def test_empty_list_pages_are_404(conn):  # noqa: F811
    client = _client(conn)
    assert client.get("/?page=1").status_code == 200
    for path in ("/?page=50", "/rubrika/ekonomika?page=50", "/istochnik/istochnik-1?page=50"):
        assert client.get(path).status_code == 404, path


def test_story_markup_has_author_and_description(conn):  # noqa: F811
    client = _client(conn)
    page = client.get("/novost/tsentrobank-azerbaydzhana-obyavil-kurs-manata-na-zavtra-1").text
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page).group(1))
    assert data["@type"] == "NewsArticle"
    assert data["author"] == {"@type": "Organization", "name": "Источник 1", "url": "https://a.az"}
    assert data["description"]


def test_home_h1_and_hreflang_default(conn):  # noqa: F811
    client = _client(conn)
    home = client.get("/").text
    assert "<h1 class=\"tag gray\">Новости Азербайджана сегодня</h1>" in home
    assert '<link rel="alternate" hreflang="x-default" href="https://gapp.az/">' in home
    assert 'hreflang="x-default" href="https://gapp.az/"' in client.get("/az").text


def test_about_page_describes_full_text(conn):  # noqa: F811
    client = _client(conn)
    ru = client.get("/o-proekte").text
    assert "только заголовок" not in ru and "с согласия изданий" in ru
    az = client.get("/az/haqqinda").text
    assert "yalnız başlığı" not in az and "razılığı ilə" in az


def _ld(page_text: str, kind: str) -> dict:
    for raw in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page_text):
        data = json.loads(raw)
        if data["@type"] == kind:
            return data
    raise AssertionError(f"нет разметки {kind}")


def test_breadcrumbs_and_site_name(conn):  # noqa: F811
    client = _client(conn)
    site = _ld(client.get("/").text, "WebSite")
    assert site["name"] == "Gapp.az" and "gapp.az" in site["alternateName"]
    rubric = _ld(client.get("/rubrika/ekonomika").text, "BreadcrumbList")["itemListElement"]
    assert [i["name"] for i in rubric] == ["Главная", "Экономика"]
    assert rubric[1]["item"] == "https://gapp.az/rubrika/ekonomika"
    az = _ld(client.get("/az/rubrika/ekonomika").text, "BreadcrumbList")["itemListElement"]
    assert az[0]["item"] == "https://gapp.az/az"
    story = _ld(client.get("/novost/tsentrobank-azerbaydzhana-obyavil-kurs-manata-na-zavtra-1").text,
                "BreadcrumbList")["itemListElement"]
    assert len(story) == 3 and story[2]["name"].startswith("Центробанк")
    for path in ("/istochnik/istochnik-1", "/glavnoe", "/o-proekte", "/kurs"):
        assert len(_ld(client.get(path).text, "BreadcrumbList")["itemListElement"]) == 2, path
    # одна разметка крошек на страницу
    assert client.get("/novost/tsentrobank-azerbaydzhana-obyavil-kurs-manata-na-zavtra-1").text.count("BreadcrumbList") == 1
