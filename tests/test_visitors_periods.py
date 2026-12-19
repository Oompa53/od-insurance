"""t407u/t408u: 'Visits last month' and 'Visits this year' tiles on the owner Overview."""
import calendar
import datetime

import pytest

from conftest import A, ROOT


@pytest.fixture(autouse=True)
def _clean():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM visitor_days")
    conn.close()
    yield


def _put(day, views, uniques):
    conn = A.db()
    with conn:
        conn.execute("INSERT OR REPLACE INTO visitor_days (day, views, uniques) VALUES (?, ?, ?)", (day, views, uniques))
    conn.close()


def _ts(y, m, d, hh=12):
    return calendar.timegm((y, m, d, hh, 0, 0))


def _summary(now):
    conn = A.db()
    try:
        return A.visitor_period_summary(conn, now)
    finally:
        conn.close()


def test_last_month_is_full_previous_calendar_month():
    _put("2026-10-31", 100, 50)   # two months ago
    _put("2026-11-01", 3, 2)
    _put("2026-11-30", 4, 3)
    _put("2026-12-01", 9, 9)      # current month
    _put("2026-12-19", 1, 1)
    s = _summary(_ts(2026, 12, 19))
    assert s["last_month"] == {"views": 7, "unique": 5, "since": "2026-11-01"}
    assert set(s["last_month"]) == set(s["today"])


def test_last_month_january_rolls_back_to_december_previous_year():
    _put("2025-11-30", 50, 20)
    _put("2025-12-01", 5, 4)
    _put("2025-12-31", 6, 1)
    _put("2026-01-01", 8, 8)
    s = _summary(_ts(2026, 1, 15))
    assert s["last_month"] == {"views": 11, "unique": 5, "since": "2025-12-01"}
    assert s["year"] == {"views": 8, "unique": 8, "since": "2026-01-01"}


def test_year_is_jan_1_through_today():
    _put("2025-12-31", 70, 30)
    _put("2026-01-01", 2, 1)
    _put("2026-06-10", 3, 3)
    _put("2026-12-19", 4, 2)
    s = _summary(_ts(2026, 12, 19))
    assert s["year"] == {"views": 9, "unique": 6, "since": "2026-01-01"}


def test_periods_zero_when_empty():
    s = _summary(_ts(2026, 12, 19))
    assert s["last_month"] == {"views": 0, "unique": 0, "since": "2026-11-01"}
    assert s["year"] == {"views": 0, "unique": 0, "since": "2026-01-01"}


def test_api_returns_new_periods(client, owner_headers):
    r = client.get("/api/admin/visitors/summary", headers=owner_headers)
    assert r.status_code == 200
    d = r.get_json()
    assert {"last_month", "year"} <= set(d)
    assert client.get("/api/admin/visitors/summary").status_code in (401, 403)


def test_periods_respect_reset(client, owner_headers):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    _put((today.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m-%d"), 5, 5)
    _put(today.strftime("%Y-%m-%d"), 2, 2)
    assert client.post("/api/admin/visitors/reset", headers=owner_headers, json={"confirm": True}).status_code == 200
    d = client.get("/api/admin/visitors/summary", headers=owner_headers).get_json()
    assert d["last_month"]["views"] == 0 and d["year"]["views"] == 0


def test_excluded_ip_visits_never_stored(client, owner_headers):
    assert client.post("/api/admin/visitors/exclude-ips", headers=owner_headers, json={"ips": "127.0.0.1"}).status_code == 200
    client.delete_cookie(A.VISITOR_COOKIE)
    client.get("/", headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537.36"})
    conn = A.db()
    n = conn.execute("SELECT COUNT(*) FROM visitor_days").fetchone()[0]
    conn.close()
    client.post("/api/admin/visitors/exclude-ips", headers=owner_headers, json={"ips": ""})
    assert n == 0


def test_tiles_markup_order_and_js():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "static" / "od-head.css").read_text(encoding="utf-8")
    ids = ['id="od-visits-today"', 'id="od-visits-yesterday"', 'id="od-visits-week"', 'id="od-visits-month"',
           'id="od-visits-last-month"', 'id="od-visits-year"']
    pos = [html.index(i) for i in ids]
    assert pos == sorted(pos)
    assert "Visits last month</p>" in html and "Visits this year</p>" in html
    assert 'id="od-visits-last-month-unique"' in html and 'id="od-visits-year-unique"' in html
    assert 'setVisitTile("last-month", d.last_month)' in js and 'setVisitTile("year", d.year)' in js
    assert ".od-tiles.od-visit-tiles { grid-template-columns: repeat(3, minmax(0, 1fr)); }" in css
    block = html[html.index('id="od-visit-counter"'):html.index('id="od-overview-status"')]
    assert " style=" not in block and " onclick" not in block
