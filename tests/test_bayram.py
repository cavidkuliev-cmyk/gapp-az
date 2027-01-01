"""Праздники и нерабочие дни 2027: даты, переносы, рабочие дни, страницы."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from gapp import bayram, config


def test_dates_2027():
    days = bayram.holiday_days(2027)
    # решение Кабмина № 418 от 16.12.2026
    assert days[date(2027, 3, 9)] == days[date(2027, 3, 10)] == "ramazan"
    assert [d.day for d, k in days.items() if k == "novruz"] == [20, 21, 22, 23, 24]
    assert [d for d, k in days.items() if k == "qurban"] == [date(2027, 5, 16), date(2027, 5, 17)]
    holidays = sum(1 for k in days.values() if k != "mourning")
    assert holidays == 19 and len(days) == 20                      # 19 праздничных + день траура


def test_transfers_follow_labour_code():
    """Каждый праздник в субботу/воскресенье даёт ровно один перенос на следующий рабочий день."""
    days = bayram.holiday_days(2027)
    on_weekend = sorted(d for d in days if d.weekday() >= 5)
    transfers = sorted(bayram.YEARS[2027]["transfers"])
    assert len(on_weekend) == len(transfers) == 6
    assert transfers == [date(2027, 1, 4), date(2027, 3, 25), date(2027, 3, 26),
                         date(2027, 5, 10), date(2027, 5, 18), date(2027, 6, 28)]
    assert all(d.weekday() < 5 and d not in days for d in transfers)


def test_work_days_match_ministry_calendar():
    assert bayram.work_days(2027) == bayram.YEARS[2027]["work_days"] == 241


def test_long_weekends():
    runs = bayram.long_weekends(2027)
    assert (date(2027, 3, 20), date(2027, 3, 28)) in runs         # Новруз: 9 дней
    assert (date(2027, 3, 6), date(2027, 3, 10)) in runs          # 8 Марта + Рамазан
    assert (date(2027, 1, 1), date(2027, 1, 4)) in runs
    assert (date(2027, 5, 15), date(2027, 5, 18)) in runs
    assert (date(2027, 6, 15), date(2027, 6, 15)) not in runs


def test_next_holiday():
    assert bayram.next_holiday(date(2027, 1, 5))[2] == "women"    # траур пропускаем
    assert bayram.next_holiday(date(2027, 12, 31))[2] == "solidarity"


@pytest.fixture()
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    from gapp.web import app
    return TestClient(app)


def test_pages(web):
    ru = web.get("/prazdniki")
    assert ru.status_code == 200 and "Праздники и выходные дни в Азербайджане в 2027 году" in ru.text
    assert "20–24 марта" in ru.text and "9–10 марта" in ru.text and "16–17 мая" in ru.text
    assert "20–28 марта: 9 дней подряд" in ru.text and '"FAQPage"' in ru.text
    assert "Перенесённый выходной" in ru.text and "241 рабочий день" in ru.text
    assert 'href="/ramazan"' in ru.text and 'hreflang' in ru.text
    az = web.get("/az/bayram-gunleri")
    assert az.status_code == 200 and "2027-ci ildə Azərbaycanda bayram və qeyri-iş günləri" in az.text
    assert "Novruz bayramı" in az.text and "Köçürülən istirahət günü" in az.text and 'href="/az/ramazan"' in az.text
    sitemap = web.get("/sitemap.xml").text
    assert "/prazdniki</loc>" in sitemap and "/az/bayram-gunleri</loc>" in sitemap
    assert 'href="/prazdniki"' in web.get("/ramazan").text
