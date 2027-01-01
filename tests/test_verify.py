import pytest
from fastapi.testclient import TestClient

from gapp import config, db

PAGES = ["/", "/az", "/o-proekte", "/video"]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db.connect().close()
    from gapp import web
    monkeypatch.setitem(web.templates.env.globals, "verify", {})
    return TestClient(web.app), web


def test_clean_verify():
    assert config.clean_verify(" 1a2b3c4d5e6f ") == "1a2b3c4d5e6f"
    assert config.clean_verify('<meta name="yandex-verification" content="a1b2c3d4e5f60718" />') == "a1b2c3d4e5f60718"
    assert config.clean_verify("<meta name='msvalidate.01' content='0123456789ABCDEF0123456789ABCDEF' />") \
        == "0123456789ABCDEF0123456789ABCDEF"
    assert config.clean_verify("abc_DEF-123xyz") == "abc_DEF-123xyz"
    assert config.clean_verify("") == ""
    assert config.clean_verify('x"><script>alert(1)</script>') == ""
    assert config.clean_verify("abc") == ""


def test_no_tags_by_default(client):
    c, _ = client
    for path in PAGES:
        r = c.get(path)
        assert r.status_code == 200, path
        assert "yandex-verification" not in r.text and "msvalidate.01" not in r.text, path


def test_tags_on_pages(client, monkeypatch):
    c, web = client
    monkeypatch.setitem(web.templates.env.globals, "verify",
                        {"msvalidate.01": "0123456789ABCDEF", "yandex-verification": "a1b2c3d4e5f60718"})
    for path in PAGES:
        r = c.get(path)
        assert '<meta name="msvalidate.01" content="0123456789ABCDEF">' in r.text, path
        assert '<meta name="yandex-verification" content="a1b2c3d4e5f60718">' in r.text, path
        assert r.text.index("yandex-verification") < r.text.index("</head>")
