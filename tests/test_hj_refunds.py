"""t368u/t388u: Happy Jump refund framework. Temporary customer acquisition special: a paid Happy Jump policy whose
coverage ends on or after the cutoff gets one 2-Xanax refund only if it has no overdose claim (no non-denied claim).
Nothing is sent automatically."""
import os
import subprocess
import sys
import time

import pytest

from conftest import A

NOW = int(time.time())
_seq = [7930000]


def _cutoff():
    conn = A.db()
    try:
        return int(A.get_setting(conn, "happy_jump_refund_cutoff_ts"))
    finally:
        conn.close()


def _policy(ptype="fulljump", status="active", paid=True, end_offset=0, test_mode=0):
    _seq[0] += 1
    pid = _seq[0]
    cfg = A.POLICIES[ptype]
    now = int(time.time())
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, test_mode)
               VALUES (?, ?, ?, ?, 2, 2, ?, ?, ?, 0, 0, ?, ?, ?, ?)""",
            (pid, "HJ%d" % pid, ptype, cfg["message"], now - 3 * 86400, _cutoff() + end_offset, cfg["max_claims"], status,
             cfg["hours"], (now - 3 * 86400) if paid else None, test_mode))
    conn.close()
    return cur.lastrowid, pid


def _claim(policy_id, player, status):
    conn = A.db()
    with conn:
        conn.execute("INSERT INTO claims (policy_id, player_id, event_text, status, created_at, source) VALUES (?, ?, 'x', ?, ?, 'manual')",
                     (policy_id, player, status, int(time.time())))
    conn.close()


def _refunds(policy_id):
    conn = A.db()
    rows = [dict(r) for r in conn.execute("SELECT * FROM policy_refunds WHERE policy_id = ?", (policy_id,))]
    conn.close()
    return rows


def _audit(policy_id):
    conn = A.db()
    rows = [r["action"] for r in conn.execute("SELECT action FROM policy_refund_audit WHERE policy_id = ? ORDER BY id", (policy_id,))]
    conn.close()
    return rows


def test_schema_and_settings_exist():
    conn = A.db()
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(policy_refunds)")]
    conn.close()
    assert cols == ["id", "policy_id", "player_id", "player_name", "policy_type", "amount_xanax", "status", "reason",
                    "created_at", "resolved_at", "resolved_by", "note",
                    "xanax_price_usd", "usd_value", "price_source", "price_recorded_at"]
    cfg_conn = A.db()
    cfg = A.hj_refund_settings(cfg_conn)
    cfg_conn.close()
    assert cfg["enabled"] and cfg["amount_xanax"] == 2 and cfg["cutoff_ts"]


def test_paid_hj_expired_after_cutoff_no_claim_queued_once():
    pol, _ = _policy()
    A.sweep_happy_jump_refunds()
    rows = _refunds(pol)
    assert len(rows) == 1 and rows[0]["status"] == "eligible" and rows[0]["amount_xanax"] == 2
    A.sweep_happy_jump_refunds()
    A.sweep_happy_jump_refunds()
    assert len(_refunds(pol)) == 1
    assert _audit(pol) == ["queued"]


def test_paid_hj_with_non_denied_claim_not_queued_denied_claim_ok(client, owner_headers):
    for st in ("pending", "needs_review", "paid"):
        pol, pid = _policy()
        _claim(pol, pid, st)
        A.sweep_happy_jump_refunds()
        assert _refunds(pol) == [], st
    pol, pid = _policy()
    _claim(pol, pid, "rejected")
    A.sweep_happy_jump_refunds()
    rows = _refunds(pol)
    assert len(rows) == 1 and rows[0]["status"] == "eligible"
    d = client.get("/api/admin/refunds?status=all", headers=owner_headers).get_json()
    row = [r for r in d["refunds"] if r["policy_id"] == pol][0]
    assert row["has_claim"] is True and row["claim_status"] == "rejected" and row["has_active_claim"] is False


def _set_claim_status(policy_id, status):
    conn = A.db()
    with conn:
        conn.execute("UPDATE claims SET status = ? WHERE policy_id = ?", (status, policy_id))
    conn.close()


def test_late_claim_auto_voids_eligible_refund_and_blocks_pay(client, owner_headers):
    pol, pid = _policy()
    A.sweep_happy_jump_refunds()
    rid = _refunds(pol)[0]["id"]
    _claim(pol, pid, "needs_review")
    # listing syncs: the refund is auto-voided by the system
    d = client.get("/api/admin/refunds?status=eligible", headers=owner_headers).get_json()
    assert not any(x["id"] == rid for x in d["refunds"])
    row = _refunds(pol)[0]
    assert row["status"] == "voided" and row["resolved_by"] == "system" and "claim filed" in row["note"]
    assert _audit(pol) == ["queued", "voided"]
    r = client.post("/api/admin/refunds/%d/pay" % rid, headers=owner_headers)
    assert r.status_code == 409 and "claim" in r.get_json()["error"]
    assert _refunds(pol)[0]["status"] == "voided"
    A.sweep_happy_jump_refunds()
    assert len(_refunds(pol)) == 1 and _refunds(pol)[0]["status"] == "voided"
    # if the claim is later denied, the system-voided refund is restored
    _set_claim_status(pol, "rejected")
    A.sweep_happy_jump_refunds()
    assert _refunds(pol)[0]["status"] == "eligible"
    assert _audit(pol) == ["queued", "voided", "restored"]


def test_late_claim_blocks_pay_even_before_sweep(client, owner_headers):
    pol, pid = _policy()
    A.sweep_happy_jump_refunds()
    rid = _refunds(pol)[0]["id"]
    _claim(pol, pid, "pending")
    r = client.post("/api/admin/refunds/%d/pay" % rid, headers=owner_headers)
    assert r.status_code == 409
    assert _refunds(pol)[0]["status"] == "voided"


def test_owner_voided_refund_not_restored():
    pol, _ = _policy()
    A.sweep_happy_jump_refunds()
    rid = _refunds(pol)[0]["id"]
    assert A.resolve_hj_refund(rid, "void", "owner choice")[0]
    A.sweep_happy_jump_refunds()
    assert _refunds(pol)[0]["status"] == "voided"


def test_dashboard_text_says_no_overdose_only():
    html = open(os.path.join(os.path.dirname(A.__file__), "index.html"), encoding="utf-8").read()
    assert ("Temporary customer acquisition special: paid Happy Jump policies with no overdose/claim get a 2 Xanax refund "
            "once coverage ends. Only first-time customers qualify, and each customer can get this refund only once. Nothing is sent automatically: send the Xanax in Torn yourself, then click <b>Mark Paid</b>.") in html
    assert "whether or not a claim was filed" not in html
    src = open(A.__file__, encoding="utf-8").read()
    assert "whether or not a claim was filed" not in src


def test_no_claim_reports_has_claim_false(client, owner_headers):
    pol, _ = _policy()
    A.sweep_happy_jump_refunds()
    d = client.get("/api/admin/refunds", headers=owner_headers).get_json()
    row = [r for r in d["refunds"] if r["policy_id"] == pol][0]
    assert row["has_claim"] is False and row["claim_status"] is None


def test_non_hj_unpaid_open_historical_and_test_policies_not_queued():
    other, _ = _policy(ptype="weekprot")
    unpaid, _ = _policy(status="pending", paid=False)
    unpaid2, _ = _policy(status="unpaid", paid=False)
    still_open, _ = _policy(end_offset=3600)
    old, _ = _policy(end_offset=-86400)
    test, _ = _policy(test_mode=1)
    rejected, _ = _policy(status="rejected")
    A.sweep_happy_jump_refunds()
    for p in (other, unpaid, unpaid2, still_open, old, test, rejected):
        assert _refunds(p) == []


def test_disabled_setting_stops_queueing():
    pol, _ = _policy()
    conn = A.db()
    with conn:
        A._set_setting(conn, "happy_jump_refund_enabled", "off")
    conn.close()
    try:
        A.sweep_happy_jump_refunds()
        assert _refunds(pol) == []
    finally:
        conn = A.db()
        with conn:
            A._set_setting(conn, "happy_jump_refund_enabled", "on")
        conn.close()
    A.sweep_happy_jump_refunds()
    assert len(_refunds(pol)) == 1


def test_owner_api_auth_list_pay_void_sweep(client, owner_headers):
    for method, path in (("get", "/api/admin/refunds"), ("post", "/api/admin/refunds/sweep"),
                         ("post", "/api/admin/refunds/1/pay"), ("post", "/api/admin/refunds/1/void")):
        assert getattr(client, method)(path).status_code == 401
        assert getattr(client, method)(path, headers={"Authorization": "Bearer nope"}).status_code == 401
    pol, pid = _policy()
    r = client.post("/api/admin/refunds/sweep", headers=owner_headers)
    assert r.status_code == 200 and r.get_json()["queued"] >= 1
    assert client.post("/api/admin/refunds/sweep", headers=owner_headers).get_json()["queued"] == 0
    d = client.get("/api/admin/refunds?status=eligible", headers=owner_headers).get_json()
    row = [x for x in d["refunds"] if x["policy_id"] == pol][0]
    assert not row["has_claim"] and d["eligible_xanax_owed"] >= 2 and "counts" in d
    assert client.get("/api/admin/refunds?status=bogus", headers=owner_headers).status_code == 400
    rid = row["id"]
    r = client.post("/api/admin/refunds/%d/pay" % rid, headers=owner_headers, json={"note": "sent in Torn"})
    assert r.status_code == 200 and r.get_json()["refund"]["status"] == "paid"
    assert r.get_json()["refund"]["resolved_by"] == "owner" and r.get_json()["refund"]["note"] == "sent in Torn"
    assert client.post("/api/admin/refunds/%d/pay" % rid, headers=owner_headers).status_code == 409
    assert client.post("/api/admin/refunds/%d/void" % rid, headers=owner_headers).status_code == 409
    A.sweep_happy_jump_refunds()
    assert len(_refunds(pol)) == 1 and _refunds(pol)[0]["status"] == "paid"
    pol2, _ = _policy()
    A.sweep_happy_jump_refunds()
    rid2 = _refunds(pol2)[0]["id"]
    r = client.post("/api/admin/refunds/%d/void" % rid2, headers=owner_headers, json={"note": "dup"})
    assert r.status_code == 200 and r.get_json()["refund"]["status"] == "voided"
    assert client.post("/api/admin/refunds/%d/pay" % rid2, headers=owner_headers).status_code == 409
    assert client.post("/api/admin/refunds/999999/pay", headers=owner_headers).status_code == 404
    assert _audit(pol) == ["queued", "paid"] and _audit(pol2) == ["queued", "voided"]
    d = client.get("/api/admin/refunds?status=voided", headers=owner_headers).get_json()
    assert any(x["id"] == rid2 for x in d["refunds"]) and all(x["status"] == "voided" for x in d["refunds"])


def test_existing_rejected_policy_refund_route_still_works(client, owner_headers):
    assert client.post("/api/admin/refunds/999999/refunded", headers=owner_headers).status_code in (400, 404)


def _cli(*args):
    env = dict(os.environ)
    return subprocess.run([sys.executable, str(A.__file__)] + list(args), capture_output=True, text=True, env=env, timeout=60)


def test_cli_commands():
    pol, pid = _policy()
    r = _cli("refund-sweep")
    assert r.returncode == 0 and "newly queued" in r.stdout, r.stdout + r.stderr
    rid = _refunds(pol)[0]["id"]
    r = _cli("refunds", "eligible")
    assert r.returncode == 0 and ("refund #%d" % rid) in r.stdout.replace("  ", " ") or ("#%d" % rid) in r.stdout
    assert "no claim" in r.stdout
    r = _cli("refunds")   # old list of rejected paid policies is unchanged
    assert "rejected paid policie(s) awaiting refund" in r.stdout
    r = _cli("refund-pay", str(rid), "sent", "by", "hand")
    assert r.returncode == 0 and _refunds(pol)[0]["status"] == "paid" and _refunds(pol)[0]["note"] == "sent by hand"
    assert _cli("refund-pay", str(rid)).returncode == 1
    assert "paid" in _cli("refunds", "paid").stdout
    pol2, _ = _policy()
    _cli("refund-sweep")
    rid2 = _refunds(pol2)[0]["id"]
    assert _cli("refund-void", str(rid2), "no").returncode == 0 and _refunds(pol2)[0]["status"] == "voided"
    assert _cli("refunds", "all").returncode == 0
    assert _audit(pol) == ["queued", "paid"] and _audit(pol2) == ["queued", "voided"]


def test_discord_notification_queued(placeholder_webhook):
    from conftest import sent
    sent()
    pol, _ = _policy()
    A.sweep_happy_jump_refunds()
    A.notify_wait(5)
    msgs = sent()
    assert any("Happy Jump refund ready" in m and ("policy #%d" % pol) in m for m in msgs), msgs
