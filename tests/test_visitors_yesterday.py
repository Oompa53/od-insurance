"""t406u: 'Visits yesterday' tile on the owner Overview."""
import datetime
import time

import pytest

from conftest import A, ROOT


@pytest.fixture(autouse=True)
def _clean():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM visitor_days")
    conn.close()
    yield


def _day(offset):
    d = datetime.datetime.now(datetime.timezone.utc).date() + datetime.timedelta(days=offset)
    return d.strftime("%Y-%m-%d")


def _put(offset, views, uniques):
    conn = A.db()
    with conn:
        conn.execute("INSERT OR REPLACE INTO visitor_days (day, views, uniques) VALUES (?, ?, ?)", (_day(offset), views, uniques))
    conn.close()


def _summary(client, owner_headers):
    r = client.get("/api/admin/visitors/summary", headers=owner_headers)
    assert r.status_code == 200
    return r.get_json()


def test_yesterday_counts_only_yesterdays_tct_day(client, owner_headers):
    _put(0, 5, 3)
    _put(-1, 7, 4)
    _put(-2, 11, 6)
    s = _summary(client, owner_headers)
    assert s["yesterday"] == {"views": 7, "unique": 4, "since": _day(-1)}
    assert s["today"]["views"] == 5
    assert set(s["yesterday"]) == set(s["today"])


def test_yesterday_zero_when_no_row(client, owner_headers):
    _put(0, 2, 1)
    assert _summary(client, owner_headers)["yesterday"] == {"views": 0, "unique": 0, "since": _day(-1)}


def test_yesterday_boundary_is_utc_midnight():
    conn = A.db()
    _put(-1, 9, 2)
    midnight = int(datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    # one second before today's 00:00 UTC is still "today" for yesterday's bucket; at 00:00 UTC yesterday is the previous day
    assert A.visitor_period_summary(conn, midnight)["yesterday"]["views"] == 9
    assert A.visitor_period_summary(conn, midnight - 1)["yesterday"]["views"] == 0
    conn.close()


def test_yesterday_respects_reset(client, owner_headers):
    _put(-1, 7, 4)
    _put(-2, 3, 1)
    r = client.post("/api/admin/visitors/reset", headers=owner_headers, json={"confirm": True, "before": _day(0)})
    assert r.status_code == 200, r.get_json()
    assert _summary(client, owner_headers)["yesterday"]["views"] == 0
    _put(-1, 7, 4)
    assert client.post("/api/admin/visitors/reset", headers=owner_headers, json={"confirm": True}).status_code == 200
    assert _summary(client, owner_headers)["yesterday"]["views"] == 0


def test_excluded_ip_visits_are_never_counted_for_yesterday(client, owner_headers):
    assert client.post("/api/admin/visitors/exclude-ips", headers=owner_headers,
                       json={"ips": "127.0.0.1"}).status_code == 200
    client.delete_cookie(A.VISITOR_COOKIE)
    client.get("/", headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537.36"})
    conn = A.db()
    n = conn.execute("SELECT COUNT(*) FROM visitor_days WHERE day = ?", (_day(0),)).fetchone()[0]
    conn.close()
    client.post("/api/admin/visitors/exclude-ips", headers=owner_headers, json={"ips": ""})
    assert n == 0   # excluded visits are not stored at all, so they can never appear in yesterday's count


def test_yesterday_tile_markup_and_js():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "static" / "od-head.css").read_text(encoding="utf-8")
    assert html.index('id="od-visits-today"') < html.index('id="od-visits-yesterday"') < html.index('id="od-visits-week"')
    assert "Visits yesterday</p>" in html and 'id="od-visits-yesterday-unique"' in html
    assert 'setVisitTile("yesterday", d.yesterday)' in js
    assert "repeat(4, minmax(0, 1fr))" in css
    block = html[html.index('id="od-visit-counter"'):html.index('id="od-overview-status"')]
    assert " style=" not in block and " onclick" not in block
