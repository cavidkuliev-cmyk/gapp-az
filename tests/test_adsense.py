import pytest
from fastapi.testclient import TestClient

from gapp import config, db

PUB = "ca-pub-2249777904040963"
PAGES = ["/", "/az", "/o-proekte", "/video", "/poisk?q=test"]
SCRIPT = f'src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={PUB}" crossorigin="anonymous"'


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "long-enough-password")
    db.connect().close()
    from gapp import web
    monkeypatch.setitem(web.templates.env.globals, "adsense_id", "")
    return TestClient(web.app), web


def test_clean_adsense_id():
    assert config.clean_adsense_id(f" {PUB} ") == PUB
    assert config.clean_adsense_id("pub-2249777904040963") == PUB
    assert config.clean_adsense_id("2249777904040963") == PUB
    assert config.clean_adsense_id("") == ""
    assert config.clean_adsense_id("ca-pub-1\"><script>") == ""


def test_off_by_default(client):
    c, _ = client
    for path in PAGES:
        assert "adsbygoogle" not in c.get(path).text, path
    assert c.get("/ads.txt").status_code == 404


def test_code_on_public_pages(client, monkeypatch):
    c, web = client
    monkeypatch.setitem(web.templates.env.globals, "adsense_id", PUB)
    for path in PAGES:
        r = c.get(path)
        assert r.status_code == 200, path
        head = r.text.split("</head>")[0]
        assert SCRIPT in head, path
        assert f'<meta name="google-adsense-account" content="{PUB}">' in head, path
    assert "adsbygoogle" not in c.get("/admin").text


def test_ads_txt(client, monkeypatch):
    c, web = client
    monkeypatch.setitem(web.templates.env.globals, "adsense_id", PUB)
    r = c.get("/ads.txt")
    assert r.status_code == 200
    assert r.text == "google.com, pub-2249777904040963, DIRECT, f08c47fec0942fa0\n"
