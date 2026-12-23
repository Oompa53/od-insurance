"""OIB-140: owner-only claim-history monitoring flags (JerBearsky [4389958] seeded once) and removal of the
customer-facing 24-hour post-expiration claim wording."""
import pathlib
import re
import time

import pytest

from conftest import A
from helpers import make_policy

ROOT = pathlib.Path(__file__).resolve().parents[1]
JER = "4389958"
OTHER = 9740501
KEY = A.MONITORED_JERBEARSKY_KEY


def q(sql, args=()):
    conn = A.db()
    try:
        with conn:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def monitored_ids():
    return {r["player_id"] for r in q("SELECT player_id FROM monitored_customers")}


def reset_seed():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM monitored_customers")
        conn.execute("DELETE FROM settings WHERE key = ?", (KEY,))
    conn.close()
    A.init_db()


@pytest.fixture(autouse=True)
def clean():
    reset_seed()
    yield
    conn = A.db()
    with conn:
        for pid in (int(JER), OTHER, 9740502):
            conn.execute("DELETE FROM claims WHERE player_id = ?", (pid,))
            conn.execute("DELETE FROM forwarded_events WHERE sender_id = ?", (pid,))
            conn.execute("DELETE FROM policies WHERE player_id = ?", (pid,))
    conn.close()
    reset_seed()


def add_claim(pid, drug="ecstasy", status="paid", payout=10):
    conn = A.db()
    with conn:
        pol = conn.execute("SELECT id FROM policies WHERE player_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        conn.execute("INSERT INTO claims (policy_id, player_id, event_text, status, created_at, drug, payout, source) "
                     "VALUES (?, ?, 'x', ?, ?, ?, ?, 'manual')", (pol["id"], pid, status, int(time.time()), drug, payout))
    conn.close()


# ---------------------------------------------------------------- seeding
def test_jerbearsky_seeded():
    rows = q("SELECT * FROM monitored_customers WHERE player_id = ?", (JER,))
    assert len(rows) == 1
    assert rows[0]["player_name"] == "JerBearsky"
    assert rows[0]["note"] == "Monitor claim history"
    assert q("SELECT value FROM settings WHERE key = ?", (KEY,))[0]["value"] == "1"


def test_seed_idempotent():
    for _ in range(3):
        A.init_db()
    assert len(q("SELECT * FROM monitored_customers WHERE player_id = ?", (JER,))) == 1


def test_unflag_survives_restart(client, owner_headers):
    r = client.delete("/api/admin/monitored/" + JER, headers=owner_headers)
    assert r.status_code == 200, r.get_json()
    assert JER not in monitored_ids()
    A.init_db()
    A.init_db()
    assert JER not in monitored_ids()


# ---------------------------------------------------------------- auth
@pytest.mark.parametrize("method,path", [("get", "/api/admin/monitored"), ("post", "/api/admin/monitored"),
                                         ("delete", "/api/admin/monitored/4389958"),
                                         ("post", "/api/admin/monitored/4389958")])
def test_owner_auth_required(client, method, path):
    r = getattr(client, method)(path, json={"player_id": "123"})
    assert r.status_code == 401
    assert "Monitor claim history" not in r.get_data(as_text=True)
    r = getattr(client, method)(path, json={"player_id": "123"}, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


# ---------------------------------------------------------------- owner CRUD + summary
def test_list_has_jerbearsky_summary(client, owner_headers):
    make_policy(int(JER), "ecstasy")
    make_policy(int(JER), "ecstasy")
    add_claim(int(JER), "ecstasy", "paid", 22)
    add_claim(int(JER), "xanax", "rejected", 5)
    d = client.get("/api/admin/monitored", headers=owner_headers).get_json()
    jer = [c for c in d["customers"] if c["player_id"] == JER]
    assert len(jer) == 1
    jer = jer[0]
    assert jer["profile_url"] == "https://www.torn.com/profiles.php?XID=4389958"
    assert jer["note"] == "Monitor claim history"
    assert jer["policy_count"] == 2
    assert jer["claim_count"] == 2
    assert jer["claims_by_status"] == {"paid": 1, "rejected": 1}
    assert jer["claims_by_drug"] == {"ecstasy": 1, "xanax": 1}
    assert jer["paid_xanax"] == 22
    dash = client.get("/api/admin/dashboard", headers=owner_headers).get_json()
    assert any(c["player_id"] == JER for c in dash["monitored_customers"])


def test_add_update_remove(client, owner_headers):
    r = client.post("/api/admin/monitored", json={"player_id": str(OTHER), "note": "Watch claims"}, headers=owner_headers)
    assert r.status_code == 200 and str(OTHER) in monitored_ids()
    r = client.post("/api/admin/monitored", json={"player_id": OTHER, "note": "Changed note"}, headers=owner_headers)
    assert r.status_code == 200
    assert q("SELECT note FROM monitored_customers WHERE player_id = ?", (str(OTHER),))[0]["note"] == "Changed note"
    assert len(q("SELECT * FROM monitored_customers WHERE player_id = ?", (str(OTHER),))) == 1
    r = client.post("/api/admin/monitored", json={"player_id": "abc"}, headers=owner_headers)
    assert r.status_code == 400
    r = client.post(f"/api/admin/monitored/{OTHER}", json={"action": "remove"}, headers=owner_headers)
    assert r.status_code == 200 and str(OTHER) not in monitored_ids()
    r = client.delete(f"/api/admin/monitored/{OTHER}", headers=owner_headers)
    assert r.status_code == 404


# ---------------------------------------------------------------- admin row flags
def test_admin_rows_flag_monitored(client, owner_headers):
    pj = make_policy(int(JER), "ecstasy")
    po = make_policy(OTHER, "ecstasy")
    add_claim(int(JER), status="needs_review")
    add_claim(OTHER, status="needs_review")
    conn = A.db()
    with conn:
        for sid in (int(JER), OTHER):
            conn.execute("INSERT INTO forwarded_events (event_id, sender_id, sender_name, event_time, outcome, reason, created_at) "
                         "VALUES (?, ?, 'x', ?, 'needs_review', 'r', ?)", (f"oib140-{sid}-{time.time_ns()}", sid, int(time.time()), int(time.time())))
    conn.close()
    claims = client.get("/api/admin/claims?which=all", headers=owner_headers).get_json()
    by = {c["player_id"]: c for c in claims}
    assert by[int(JER)]["monitored"] is True and by[int(JER)]["monitored_note"] == "Monitor claim history"
    assert by[OTHER]["monitored"] is False and by[OTHER]["monitored_note"] is None
    pol = client.get("/api/admin/policies?limit=1000", headers=owner_headers).get_json()["items"]
    bp = {p["id"]: p for p in pol}
    assert bp[pj]["monitored"] is True and bp[po]["monitored"] is False
    fw = {f["sender_id"]: f for f in client.get("/api/admin/forwards?show_closed=1", headers=owner_headers).get_json()}
    assert fw[int(JER)]["monitored"] is True and fw[OTHER]["monitored"] is False
    dash = client.get("/api/admin/dashboard", headers=owner_headers).get_json()
    assert any(c["player_id"] == int(JER) and c["monitored"] for c in dash["claims"])


# ---------------------------------------------------------------- no leaks
def test_public_surfaces_do_not_leak(client):
    make_policy(int(JER), "ecstasy")
    for path in ("/", "/static/app.js", "/api/coverage/4389958", "/healthz", "/api/policies", "/api/stats"):
        r = client.get(path)
        body = r.get_data(as_text=True)
        # The owner dashboard markup ships in the page/script but is hidden until owner sign-in; it must carry no data.
        assert '"monitored_note"' not in body and "monitored_customers" not in body, path
    root = client.get("/").get_data(as_text=True)
    cut = root.index('<section id="owner-dashboard"')
    assert "Monitor claim history" not in root[:cut] and "Monitored" not in root[:cut]
    r = client.post("/api/history", json={"player_id": int(JER)})
    assert "monitored" not in r.get_data(as_text=True)
    html = (ROOT / "index.html").read_text()
    owner_start = html.index('<section id="owner-dashboard"')
    assert "Monitored customers" not in html[:owner_start]
    assert 'id="od-sec-monitored"' in html[owner_start:]


# ---------------------------------------------------------------- 24h wording
POST_EXPIRY = re.compile(r"24\s*(?:hours?|hrs?|h)\s+(?:of|after)\s+(?:the\s+)?(?:coverage|policy)\s+(?:ending|ended|ends|expir\w*)"
                         r"|within\s+24\s+hours\s+of\s+(?:coverage|policy)\s+expir"
                         r"|ended more than 24 hours ago", re.I)


def customer_html():
    html = (ROOT / "index.html").read_text()
    return html[:html.index('<section id="owner-dashboard"')]


def test_customer_page_has_no_24h_claim_wording():
    cust = customer_html()
    assert not POST_EXPIRY.search(cust)
    assert not re.search(r"within 24 hours", cust, re.I)
    assert "forward your overdose event to" in cust   # the rest of the sentence is kept


def test_customer_api_errors_have_no_24h_post_expiry_wording():
    src = (ROOT / "app.py").read_text()
    assert "Manual claims must be filed within 24 hours of coverage ending." not in src
    assert "This policy is no longer open for manual claims." in src


def test_keyless_claim_after_grace_message(client):
    now = int(time.time())
    make_policy(9740502, "ecstasy", paid_ago=3 * 86400, ends_in=-2 * 86400)
    pol = q("SELECT id FROM policies WHERE player_id = ?", (9740502,))[0]["id"]
    ev = time.strftime("%H:%M:%S - %d/%m/%y", time.gmtime(now - 2 * 86400 - 60)) + \
        " You popped the ecstasy pill into your mouth. You overdosed."
    r = client.post("/api/claim/manual", json={"player_id": 9740502, "policy_id": pol, "event_text": ev})
    body = r.get_data(as_text=True)
    assert not POST_EXPIRY.search(body), body
