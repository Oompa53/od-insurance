"""t400u: /api/ responses are no-store, and an expired owner session dims the stale Owner Dashboard."""
import os

from conftest import A, ROOT


def _src(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
        return fh.read()


def test_api_responses_are_no_store(client):
    for path in ("/api/status", "/api/admin/policies", "/api/admin/dashboard", "/api/testimonials", "/api/does-not-exist"):
        r = client.get(path)
        assert r.headers.get("Cache-Control") == "no-store", (path, r.headers.get("Cache-Control"))
    r = client.post("/api/admin/login", json={"api_key": "wrong"})
    assert r.headers.get("Cache-Control") == "no-store"


def test_csv_export_keeps_no_store_and_static_unchanged(client, owner_headers):
    r = client.get("/api/admin/export/policies.csv", headers=owner_headers)
    assert r.status_code == 200 and r.headers.get("Cache-Control") == "no-store"
    assert client.get("/favicon.ico").headers.get("Cache-Control") == "public, max-age=86400"
    assert client.get("/static/app.js").headers.get("Cache-Control") == "no-cache"
    assert client.get("/").headers.get("Cache-Control") != "no-store"


def test_expired_owner_session_dims_dashboard_and_relogin_restores():
    js = _src("static/app.js")
    css = _src("static/od-body.css")
    start = js.index("    function odSessionExpired() {")
    body = js[start:js.index("\n    }", start)]
    assert "odMarkDashboardStale(true);" in body
    assert "function odMarkDashboardStale(stale)" in js
    assert 'classList.toggle("od-dash-stale", !!stale)' in js
    # both owner sign-in paths restore normal styling and reload fresh data
    assert js.count("odMarkDashboardStale(false);") == 2
    for i in [i for i in range(len(js)) if js.startswith("odMarkDashboardStale(false);", i)]:
        assert "loadDashboard();" in js[i:i + 80]
    assert "#owner-dashboard.od-dash-stale > *:not(.od-head):not(#dash-message)" in css
    assert 'cache: "no-store",   // t400u' in js
