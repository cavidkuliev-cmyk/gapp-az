import pytest


@pytest.fixture(autouse=True)
def no_home_cache(monkeypatch):
    """Тесты меняют базу между запросами, поэтому кэш главной в них выключен (кроме теста самого кэша)."""
    from gapp import web
    monkeypatch.setattr(web, "HOME_CACHE_SECONDS", 0)
    web._home_cache.clear()


@pytest.fixture(autouse=True)
def no_indexnow(monkeypatch):
    """Тесты сборщика не должны слать адреса в Bing и Яндекс (кроме тестов самого IndexNow)."""
    from gapp import config
    monkeypatch.setattr(config, "INDEXNOW_ON", False)
