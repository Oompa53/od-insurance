"""t343u regression: an OLD database upgraded in place (as on Railway, where init_db runs on the existing volume DB)
must list every owner report, load each one (Visitors included), serve the Overview visitor counter, and an expired
owner session must give a clear JSON 401 (the page shows it instead of an empty Reports list)."""
import os
import shutil
import sqlite3
import tempfile
import time

import pytest

from conftest import A, OWNER_KEY, ROOT

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux) Chrome/120 Safari/537.36"}


@pytest.fixture()
def old_db(monkeypatch):
    d = tempfile.mkdtemp(prefix="od-olddb-")
    path = os.path.join(d, "old.db")
    conn = sqlite3.connect(path)
    conn.executescript((ROOT / "tests" / "data" / "old_schema.sql").read_text(encoding="utf-8"))
    cols = [r[1] for r in conn.execute("PRAGMA table_info(policies)")]
    now = int(time.time())
    row = {"player_id": 1234567, "player_name": "Old", "policy_type": "weekprot", "message": "x", "premium": 20,
           "xanax_sent": 20, "created_at": now - 9000, "end_time": now + 86400, "max_claims": 2, "claims_used": 0,
           "has_overdose_x": 0, "status": "active", "paid_at": now - 8000, "duration_hours": 168}
    use = {k: v for k, v in row.items() if k in cols}
    conn.execute("INSERT INTO policies (%s) VALUES (%s)" % (", ".join(use), ", ".join("?" * len(use))), list(use.values()))
    conn.commit()
    conn.close()
    monkeypatch.setattr(A, "DB_PATH", path)
    A.init_db()          # upgrade in place, like a deploy on the existing volume
    A.init_db()          # and again (every start runs it)
    yield path
    shutil.rmtree(d, ignore_errors=True)


def test_old_schema_really_is_old():
    sql = "\n".join(l for l in (ROOT / "tests" / "data" / "old_schema.sql").read_text(encoding="utf-8").splitlines()
                    if not l.startswith("--"))
    assert "CREATE TABLE policies" in sql and "visitor_days" not in sql and "testimonials" not in sql and "referral" not in sql


def test_every_report_lists_and_loads_on_upgraded_db(old_db, client):
    tok = client.post("/api/admin/login", json={"api_key": OWNER_KEY}).get_json()["token"]
    h = {"Authorization": "Bearer " + tok}
    r = client.get("/api/admin/reports", headers=h)
    assert r.status_code == 200
    names = [x["name"] for x in r.get_json()["reports"]]
    assert names == [n for n, _, _ in A.report_spec()] and "visitors" in names and len(names) >= 20
    for n in names:
        rep = client.get("/api/admin/reports/" + n, headers=h)
        assert rep.status_code == 200, (n, rep.get_json())
        assert isinstance(rep.get_json()["rows"], list)
        assert client.get("/api/admin/export/%s.csv" % n, headers=h).status_code == 200, n


def test_visitor_counter_on_upgraded_db(old_db, client):
    client.delete_cookie(A.VISITOR_COOKIE)
    client.get("/", headers=UA, environ_base={"REMOTE_ADDR": "203.0.113.50"})
    tok = client.post("/api/admin/login", json={"api_key": OWNER_KEY}).get_json()["token"]
    s = client.get("/api/admin/visitors/summary", headers={"Authorization": "Bearer " + tok}).get_json()
    assert s["today"] == {"views": 1, "unique": 1, "since": time.strftime("%Y-%m-%d", time.gmtime())}
    assert s["week"]["views"] >= 1 and s["month"]["views"] >= 1 and len(s["updated_tct"]) == 5


def test_expired_session_gives_json_401(old_db, client, monkeypatch):
    tok = client.post("/api/admin/login", json={"api_key": OWNER_KEY}).get_json()["token"]
    monkeypatch.setattr(A, "_ADMIN_SECRET", b"a-new-process-after-a-redeploy")
    for path in ("/api/admin/reports", "/api/admin/visitors/summary"):
        r = client.get(path, headers={"Authorization": "Bearer " + tok})
        assert r.status_code == 401 and "expired" in r.get_json()["error"]


def test_page_reports_the_expired_session_instead_of_an_empty_list():
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    seg = js[js.index("async function loadReportList("):js.index("let reportShownQuery")]
    assert "Array.isArray(data.reports)" in seg and "OD_SESSION_EXPIRED" in seg and "Could not load the report list" in seg
    assert "catch (e) {}" not in seg
    assert "if (res.status === 401) odSessionExpired();" in js


def test_visitor_tiles_owner_only_and_csp_clean():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    i = html.index('id="od-visit-counter"')
    assert html.index('id="owner-dashboard"') < html.index('id="od-overview-status"') < html.index('id="od-sec-overview"') < i < html.index('id="od-attention"')
    for label in ("Visits today", "Visits this week", "Visits this month"):
        assert html.count(label) == 1
    block = html[i:html.index('id="od-attention"')]
    assert " style=" not in block and " onclick" not in block
