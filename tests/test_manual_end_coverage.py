"""t428u: owner 'End Coverage' button: POST /api/admin/policies/<id>/end-coverage."""
import os
import time

import pytest

from conftest import A, ROOT, player_key, OWNER_KEY

NOW = int(time.time())
PID = 9720001


def _clear():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM policy_snapshots WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN 9720000 AND 9720999)")
        conn.execute("DELETE FROM claims WHERE player_id BETWEEN 9720000 AND 9720999")
        conn.execute("DELETE FROM od_trackers WHERE player_id BETWEEN 9720000 AND 9720999")
        conn.execute("DELETE FROM policy_refund_audit WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN 9720000 AND 9720999)")
        conn.execute("DELETE FROM policy_refunds WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN 9720000 AND 9720999)")
        conn.execute("DELETE FROM policies WHERE player_id BETWEEN 9720000 AND 9720999")
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    conn = A.db()
    saved = {k: A.get_setting(conn, k) for k in ("happy_jump_refund_enabled", "happy_jump_refund_cutoff_ts")}
    conn.close()
    _clear()
    yield
    _clear()
    conn = A.db()
    with conn:
        for k, v in saved.items():
            if v is not None:
                conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
    conn.close()


def make(pid=PID, ptype="monthly", status="active", paid=True, ends_in=10 * 86400, refund=None, dose_cap=None):
    cfg = A.POLICIES[ptype]
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, multiplier, refund_status, dose_cap)
               VALUES (?, 'ME', ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, 1, ?, ?)""",
            (pid, ptype, cfg["message"], cfg["base"], cfg["base"], NOW - 3600,
             (NOW + ends_in) if paid else 0, cfg["max_claims"], status, cfg["hours"],
             (NOW - 3600) if paid else None, refund, cfg.get("dose_cap", 0) if dose_cap is None else dose_cap))
        rid = cur.lastrowid
        if paid:
            A.save_policy_snapshot(conn, rid, {"overdoses": 0, "xanax": 10, "ecstasy": 5}, NOW - 3600, "activation")
    conn.close()
    return rid


def row(i):
    conn = A.db()
    r = conn.execute("SELECT * FROM policies WHERE id = ?", (i,)).fetchone()
    conn.close()
    return r


def end(client, i, body=None, owner=True):
    h = None
    if owner:
        lr = client.post("/api/admin/login", json={"api_key": OWNER_KEY})
        h = {"Authorization": "Bearer " + lr.get_json()["token"]}
    return client.post("/api/admin/policies/%d/end-coverage" % i, json=body or {}, headers=h)


def test_requires_owner(client):
    i = make()
    r = end(client, i, owner=False)
    assert r.status_code == 401
    r = client.post("/api/admin/policies/%d/end-coverage" % i, json={}, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401
    assert row(i)["end_reason"] is None


def test_end_active_policy(client):
    i = make()
    before = int(time.time())
    r = end(client, i, {"reason": "  Successful   jump verified "})
    assert r.status_code == 200, r.get_json()
    p = row(i)
    assert p["end_reason"] == "manual_end" and before <= p["end_time"] <= int(time.time())
    assert p["manual_end_reason"] == "Successful jump verified" and p["manual_ended_at"]
    now = int(time.time())
    assert A.status_of(p, now) == "expired"
    assert A.end_reason_of(p, now) == "manual_end"
    assert A.status_label_of(p, "expired", now) == "Ended manually"


def test_default_reason_and_cap(client):
    i = make()
    assert end(client, i, {"reason": "   "}).status_code == 200
    assert row(i)["manual_end_reason"] == "Manually ended by owner"
    j = make(pid=PID + 1)
    assert end(client, j, {"reason": "x" * 500}).status_code == 200
    assert len(row(j)["manual_end_reason"]) == 200


def test_removed_from_potential_losses_and_dose_tracking(client):
    i = make(ptype="monthly")
    conn = A.db()
    n0 = A.potential_losses(conn, int(time.time()))["active_policies"]
    conn.close()
    assert end(client, i).status_code == 200
    conn = A.db()
    n1 = A.potential_losses(conn, int(time.time()))["active_policies"]
    with conn:
        A.update_dose_usage(conn, PID, {"xanax": 50, "ecstasy": 5}, int(time.time()))
    conn.close()
    assert n1 == n0 - 1
    assert row(i)["doses_used"] is None and row(i)["end_reason"] == "manual_end"


def test_manual_claim_after_end_rejected(client):
    i = make()
    end(client, i)
    p = row(i)
    t = int(p["end_time"]) + 600
    ok, msg = A.assess_manual_claim(p, {"drug": "xanax", "od_time": t}, t + 60)
    assert ok is False and "ended manually" in msg
    ok, _ = A.assess_manual_claim(p, {"drug": "xanax", "od_time": int(p["end_time"]) - 600}, t)
    assert ok is True  # an overdose while covered can still be claimed within the 24h window


def test_auto_od_after_end_not_covered(client):
    i = make()
    end(client, i)
    p = row(i)
    t = int(p["end_time"]) + 600
    conn = A.db()
    out = A.classify_overdose(conn, PID, 1, "xanax", None, t - 10, t, t + 60)
    conn.close()
    assert out[0] == "not_covered" and "ended manually" in out[3]


def test_rejects_non_active(client):
    pend = make(status="pending", paid=False)
    assert end(client, pend).status_code == 400
    exp = make(pid=PID + 1, ends_in=-3600)
    assert end(client, exp).status_code == 400
    ref = make(pid=PID + 2, refund="refunded")
    assert end(client, ref).status_code == 400
    assert end(client, 99999999).status_code == 404
    act = make(pid=PID + 3)
    assert end(client, act).status_code == 200
    assert end(client, act).status_code == 400  # already ended
    for i in (pend, exp, ref):
        assert row(i)["end_reason"] is None


def test_reason_not_leaked_to_customers(client):
    i = make()
    end(client, i, {"reason": "SECRET OWNER NOTE"})
    d = client.get("/api/coverage/%d" % PID)
    assert b"SECRET OWNER NOTE" not in d.data and b"manual_end" not in d.data
    h = client.post("/api/history/%d" % PID, json={"api_key": player_key(PID)})
    assert h.status_code == 200
    assert b"SECRET OWNER NOTE" not in h.data and b"manual_end" not in h.data
    p = row(i)
    assert A._customer_status_label(p, "expired", int(time.time())) == "Expired"


def test_owner_dashboard_lists_reason(client):
    i = make()
    end(client, i, {"reason": "Dose verified"})
    lr = client.post("/api/admin/login", json={"api_key": OWNER_KEY})
    r = client.get("/api/admin/policies", headers={"Authorization": "Bearer " + lr.get_json()["token"]})
    assert r.status_code == 200
    items = r.get_json().get("items", [])
    mine = [p for p in items if p["id"] == i]
    assert mine and mine[0]["manual_end_reason"] == "Dose verified" and mine[0]["end_reason_label"] == "Ended manually"


def test_frontend_button():
    js = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
    assert 'actBtn("End Coverage", ["endCoverage", Number(p.id)], "amber", "od-btn-xxs")' in js
    css = open(os.path.join(ROOT, "static", "od-head.css"), encoding="utf-8").read()
    assert ".od-btn-xxs" in css
    assert 'p.status === "active" && !p.refund_status' in js
    assert "async function endCoverage(id)" in js
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    assert "onclick=" not in html


def _ensure_hj_special_enabled():
    conn = A.db()
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('happy_jump_refund_enabled', 'on')")
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('happy_jump_refund_cutoff_ts', ?)", (str(NOW - 86400),))
    conn.close()


def test_manual_end_fulljump_immediately_queues_refund_alerts_and_flags_dashboard(client, placeholder_webhook):
    from conftest import sent
    _ensure_hj_special_enabled()
    sent()
    i = make(ptype="fulljump")
    r = end(client, i, {"reason": "Successful jump verified"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["hj_refund_queued"] is True and body["hj_refund_id"] > 0 and body["hj_refund_xanax"] == 2
    assert "Happy Jump refund #" in body["message"]
    assert row(i)["status"] == "expired"
    # Registered in policy_refunds immediately
    conn = A.db()
    ref = conn.execute("SELECT * FROM policy_refunds WHERE policy_id = ?", (i,)).fetchone()
    conn.close()
    assert ref is not None and ref["status"] == "eligible" and ref["amount_xanax"] == 2
    assert "ended manually" in (ref["reason"] or "")
    # Discord alert triggered immediately
    A.notify_wait(5)
    msgs = sent()
    assert any("Happy Jump refund ready" in m and ("policy #%d" % i) in m for m in msgs), msgs
    # Dashboard API flags it in hj_refunds_eligible and /api/admin/refunds lists it
    lr = client.post("/api/admin/login", json={"api_key": OWNER_KEY})
    hdrs = {"Authorization": "Bearer " + lr.get_json()["token"]}
    dash = client.get("/api/admin/dashboard", headers=hdrs).get_json()
    assert dash["hj_refunds_eligible"] >= 1 and dash["hj_refunds_eligible_xanax"] >= 2
    refs = client.get("/api/admin/refunds?status=eligible", headers=hdrs).get_json()["refunds"]
    assert any(x["policy_id"] == i for x in refs)


def test_already_manually_ended_fulljump_caught_by_sweep():
    _ensure_hj_special_enabled()
    i = make(ptype="fulljump")
    # Simulate a policy manually ended before this fix (status still 'active', end_time <= now, end_reason 'manual_end')
    conn = A.db()
    with conn:
        conn.execute("UPDATE policies SET end_time = ?, end_reason = 'manual_end', manual_end_reason = 'Verified' WHERE id = ?",
                     (NOW - 30, i))
    conn.close()
    n = A.sweep_happy_jump_refunds(now=int(time.time()))
    assert n >= 1
    conn = A.db()
    ref = conn.execute("SELECT * FROM policy_refunds WHERE policy_id = ?", (i,)).fetchone()
    conn.close()
    assert ref is not None and ref["status"] == "eligible"


def test_manual_end_fulljump_with_claim_or_test_mode_no_refund(client):
    _ensure_hj_special_enabled()
    # 1. With an existing non-rejected claim
    i = make(ptype="fulljump")
    conn = A.db()
    with conn:
        conn.execute("""INSERT INTO claims (policy_id, player_id, event_text, status, created_at)
                        VALUES (?, ?, 'OD event', 'pending', ?)""", (i, PID, NOW - 60))
    conn.close()
    r = end(client, i)
    assert r.status_code == 200 and r.get_json()["hj_refund_queued"] is False
    # 2. Test-mode fulljump
    j = make(pid=PID + 1, ptype="fulljump")
    conn = A.db()
    with conn:
        conn.execute("UPDATE policies SET test_mode = 1 WHERE id = ?", (j,))
    conn.close()
    r2 = end(client, j)
    assert r2.status_code == 200 and r2.get_json()["hj_refund_queued"] is False
    conn = A.db()
    assert conn.execute("SELECT COUNT(*) FROM policy_refunds WHERE policy_id IN (?, ?)", (i, j)).fetchone()[0] == 0
    conn.close()


def test_manual_end_non_fulljump_no_hj_refund(client):
    _ensure_hj_special_enabled()
    ids = []
    for k, ptype in enumerate(("monthly", "weekprot", "xanax1")):
        i = make(pid=PID + k, ptype=ptype)
        ids.append(i)
        r = end(client, i)
        assert r.status_code == 200 and r.get_json()["hj_refund_queued"] is False
    conn = A.db()
    assert conn.execute("SELECT COUNT(*) FROM policy_refunds WHERE policy_id IN (?, ?, ?)", tuple(ids)).fetchone()[0] == 0
    conn.close()
