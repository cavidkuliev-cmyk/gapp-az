import pytest
from fastapi.testclient import TestClient

from gapp import config, db

GA = "G-0PL703YY34"
PAGES = ["/", "/az", "/o-proekte", "/video", "/poisk?q=test"]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "long-enough-password")
    db.connect().close()
    from gapp import web
    monkeypatch.setitem(web.templates.env.globals, "ga_id", "")
    return TestClient(web.app), web


def test_clean_ga_id():
    assert config.clean_ga_id(" G-0PL703YY34 ") == GA
    assert config.clean_ga_id("") == ""
    assert config.clean_ga_id("GTM-ABC123") == ""
    assert config.clean_ga_id("G-1');alert(1);//") == ""


def test_no_tag_when_disabled(client):
    c, _ = client
    for path in PAGES:
        r = c.get(path)
        assert r.status_code == 200, path
        assert "googletagmanager" not in r.text, path


def test_tag_on_public_pages(client, monkeypatch):
    c, web = client
    monkeypatch.setitem(web.templates.env.globals, "ga_id", GA)
    for path in PAGES:
        r = c.get(path)
        assert r.status_code == 200, path
        assert f'src="https://www.googletagmanager.com/gtag/js?id={GA}"' in r.text, path
        assert f"gtag('config','{GA}')" in r.text, path
        assert "gtm.js" not in r.text


def test_admin_has_no_tag(client, monkeypatch):
    c, web = client
    monkeypatch.setitem(web.templates.env.globals, "ga_id", GA)
    r = c.get("/admin")
    assert r.status_code == 200
    assert "googletagmanager" not in r.text
