"""t341u: server-side visitor counter. Counts GET / only, skips bots/API/static/healthz/HEAD, dedupes daily uniques,
excludes the owner by cookie (set on owner login, kept after logout) or by excluded IP, owner-only (Bearer), reset,
and never stores raw IPs or user agents."""
import glob
import os
import subprocess
import sys
import time

import pytest

from conftest import A, OWNER_KEY, ROOT, TMP

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537.36"}
UA2 = {"User-Agent": "Mozilla/5.0 (X11; Linux) Firefox/121.0"}


def _reset_all():
    conn = A.db()
    with conn:
        for t in ("visitor_days", "visitor_hashes", "visitor_salts", "visitor_owner_tokens"):
            conn.execute("DELETE FROM " + t)
        conn.execute("DELETE FROM settings WHERE key = 'visitor_exclude_ips'")
    conn.close()


@pytest.fixture(autouse=True)
def _fresh_cookies(client, request):
    if "owner_headers" in request.fixturenames:
        request.getfixturevalue("owner_headers")   # logging in sets the exclusion cookie; clear it afterwards
    client.delete_cookie(A.VISITOR_COOKIE)
    yield


def _today():
    conn = A.db()
    r = conn.execute("SELECT views, uniques FROM visitor_days WHERE day = ?", (time.strftime("%Y-%m-%d", time.gmtime()),)).fetchone()
    conn.close()
    return (r["views"], r["uniques"]) if r else (0, 0)


def _visit(client, headers=UA, ip="203.0.113.10", path="/", method="GET"):
    return client.open(path, method=method, headers=headers, environ_base={"REMOTE_ADDR": ip})


def setup_function(_f):
    _reset_all()


def test_counts_page_view_and_dedupes_uniques(client):
    r = _visit(client)
    assert r.status_code == 200
    assert "Set-Cookie" not in r.headers                       # normal visitors get no cookie
    _visit(client)
    assert _today() == (2, 1)
    _visit(client, UA2)
    _visit(client, UA, ip="203.0.113.11")
    assert _today() == (4, 3)


def test_skips_bots_api_static_healthz_head(client):
    for ua in ("", "Googlebot/2.1", "SomeCrawler", "spider", "Slurp", "curl/8.0", "Wget/1.21", "python-requests/2.31",
               "HeadlessChrome/120", "UptimeRobot monitor"):
        _visit(client, {"User-Agent": ua})
    _visit(client, path="/api/testimonials")
    _visit(client, path="/static/app.js")
    _visit(client, path="/healthz")
    _visit(client, method="HEAD")
    assert _today() == (0, 0)


def test_owner_login_sets_cookie_and_excludes(client):
    r = client.post("/api/admin/login", json={"api_key": OWNER_KEY})
    assert r.status_code == 200
    cookie = r.headers.get("Set-Cookie", "")
    assert cookie.startswith(A.VISITOR_COOKIE + "=") and "HttpOnly" in cookie and "SameSite=Lax" in cookie
    token = client.get_cookie(A.VISITOR_COOKIE).value
    assert OWNER_KEY not in token and "key" not in A.VISITOR_COOKIE
    conn = A.db()
    stored = [x[0] for x in conn.execute("SELECT token_hash FROM visitor_owner_tokens")]
    conn.close()
    assert stored and token not in stored                       # only a hash is stored
    _visit(client)
    assert _today() == (0, 0)
    # logout must not clear the exclusion
    tok = r.get_json()["token"]
    out = client.post("/api/admin/logout", headers={"Authorization": "Bearer " + tok})
    assert out.status_code == 200
    assert A.VISITOR_COOKIE not in out.headers.get("Set-Cookie", "") or "Max-Age=0" not in out.headers.get("Set-Cookie", "")
    assert client.get_cookie(A.VISITOR_COOKIE) is not None
    _visit(client)
    assert _today() == (0, 0)


def test_https_login_cookie_is_secure(client):
    r = client.post("/api/admin/login", json={"api_key": OWNER_KEY}, base_url="https://localhost")
    assert "Secure" in r.headers.get("Set-Cookie", "")


def test_forged_cookie_is_counted(client):
    client.set_cookie(A.VISITOR_COOKIE, "not-a-real-token")
    _visit(client)
    client.delete_cookie(A.VISITOR_COOKIE)
    assert _today() == (1, 1)


def test_exclude_and_stop_excluding_buttons(client, owner_headers):
    client.delete_cookie(A.VISITOR_COOKIE)
    assert client.post("/api/admin/visitors/exclude", headers=owner_headers).status_code == 200
    st = client.get("/api/admin/visitors/exclusion", headers=owner_headers).get_json()
    assert st["browser_excluded"] is True
    _visit(client)
    assert _today() == (0, 0)
    assert client.post("/api/admin/visitors/include", headers=owner_headers).status_code == 200
    assert client.get("/api/admin/visitors/exclusion", headers=owner_headers).get_json()["browser_excluded"] is False
    _visit(client)
    assert _today() == (1, 1)


def test_excluded_ip_setting(client, owner_headers):
    r = client.post("/api/admin/visitors/exclude-ips", headers=owner_headers, json={"ips": "198.51.100.7, 2001:db8::1"})
    assert r.status_code == 200
    assert client.post("/api/admin/visitors/exclude-ips", headers=owner_headers, json={"ips": "nope"}).status_code == 400
    _visit(client, ip="198.51.100.7")
    _visit(client, ip="2001:db8::1")
    assert _today() == (0, 0)
    _visit(client, ip="198.51.100.8")
    assert _today() == (1, 1)
    st = client.get("/api/admin/visitors/exclusion", headers=owner_headers).get_json()
    assert st["current_ip"] and "exclude_ips" in st


def test_owner_auth_required(client):
    for path, method in (("/api/admin/visitors/exclusion", "GET"), ("/api/admin/visitors/exclude", "POST"),
                         ("/api/admin/visitors/include", "POST"), ("/api/admin/visitors/exclude-ips", "POST"),
                         ("/api/admin/visitors/reset", "POST"), ("/api/admin/reports/visitors", "GET"),
                         ("/api/admin/export/visitors.csv", "GET")):
        assert client.open(path, method=method, json={"confirm": True}).status_code == 401, path
        # a body owner key is not accepted on the visitor routes: Bearer only
        assert client.open(path, method=method, json={"confirm": True, "api_key": OWNER_KEY}).status_code == 401, path


def test_report_periods_and_date_range(client, owner_headers):
    _visit(client)
    _visit(client, UA2)
    conn = A.db()
    with conn:
        conn.execute("INSERT INTO visitor_days (day, views, uniques) VALUES ('2020-01-01', 5, 4)")
    conn.close()
    rep = client.get("/api/admin/reports/visitors", headers=owner_headers).get_json()
    assert rep["title"] == "Visitors" and rep["columns"] == ["day", "page_views", "daily_unique_visitors"]
    assert rep["totals"]["page_views"] == 7 and rep["totals"]["daily_unique_visitors"] == 6
    assert rep["periods"]["today"] == {"page_views": 2, "daily_unique_visitors": 2}
    assert rep["periods"]["all_time"]["page_views"] == 7
    rep = client.get("/api/admin/reports/visitors?from=2020-01-01&to=2020-01-02", headers=owner_headers).get_json()
    assert [r["day"] for r in rep["rows"]] == ["2020-01-01"]
    names = [x["name"] for x in client.get("/api/admin/reports", headers=owner_headers).get_json()["reports"]]
    assert "visitors" in names


def test_reset_all_and_before(client, owner_headers):
    _visit(client)
    conn = A.db()
    with conn:
        conn.execute("INSERT INTO visitor_days (day, views, uniques) VALUES ('2020-01-01', 5, 4)")
    conn.close()
    assert client.post("/api/admin/visitors/reset", headers=owner_headers, json={}).status_code == 400
    r = client.post("/api/admin/visitors/reset", headers=owner_headers, json={"confirm": True, "before": "2021-01-01"})
    assert r.status_code == 200 and r.get_json()["deleted_days"] == 1
    assert _today() == (1, 1)
    r = client.post("/api/admin/visitors/reset", headers=owner_headers, json={"confirm": True})
    assert r.status_code == 200 and _today() == (0, 0)


def test_nothing_raw_is_stored_and_old_hashes_purged(client):
    _visit(client, ip="203.0.113.77")
    conn = A.db()
    with conn:
        conn.execute("INSERT INTO visitor_hashes (day, h) VALUES ('2020-01-01', 'old')")
        conn.execute("INSERT INTO visitor_salts (day, salt) VALUES ('2020-01-01', 'oldsalt')")
    conn.close()
    _visit(client, UA2, ip="203.0.113.78")
    conn = A.db()
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    old = conn.execute("SELECT COUNT(*) FROM visitor_hashes WHERE day = '2020-01-01'").fetchone()[0]
    oldsalt = conn.execute("SELECT COUNT(*) FROM visitor_salts WHERE day = '2020-01-01'").fetchone()[0]
    conn.close()
    assert old == 0 and oldsalt == 0
    blob = b"".join(open(f, "rb").read() for f in glob.glob(os.path.join(TMP, "*.db*")))
    for raw in (b"203.0.113.77", b"203.0.113.78", b"Chrome/120", b"Firefox/121"):
        assert raw not in blob, raw


def test_daily_summary_line(client):
    conn = A.db()
    y = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))
    with conn:
        conn.execute("INSERT OR REPLACE INTO visitor_days (day, views, uniques) VALUES (?, 9, 6)", (y,))
    txt = A.daily_summary_text(conn)
    conn.close()
    assert "Visitors yesterday: 9 views, 6 unique" in txt


def test_cli(client):
    _visit(client)
    env = dict(os.environ, NOTIFY_DISABLE="all")
    run = lambda *a, **kw: subprocess.run([sys.executable, str(ROOT / "app.py"), *a], capture_output=True, text=True, env=env, timeout=120, **kw)
    out = run("visitors")
    assert out.returncode == 0 and "daily_unique_visitors" in out.stdout and "All time:" in out.stdout
    assert run("visitors", "abc").returncode == 1
    assert run("visitors", "reset", input="no\n").returncode == 1 and _today() == (1, 1)
    assert run("visitors", "reset", "--yes").returncode == 0 and _today() == (0, 0)
    assert run("setting", "visitor_exclude_ips", "198.51.100.9").returncode == 0


def test_dashboard_markup_owner_only():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    for s in ("Exclude this browser", "Stop excluding this browser", "Save excluded IPs", "Reset visitor counts"):
        assert s in html
    assert html.index('id="owner-dashboard"') < html.index('id="od-visitors"')
    assert 'data-click="visitorReset"' in html and 'data-click="visitorRange"' in html
    assert "document.cookie" not in js
