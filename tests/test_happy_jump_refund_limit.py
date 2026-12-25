"""t471u: each customer can qualify for and receive only ONE Happy Jump refund under the no-OD special."""
import sqlite3
import time

import pytest

from conftest import A

_seq = [7950000]


def _cutoff():
    conn = A.db()
    try:
        return int(A.get_setting(conn, "happy_jump_refund_cutoff_ts"))
    finally:
        conn.close()


def _player():
    _seq[0] += 1
    return _seq[0]


def _policy(player, ptype="fulljump", end_offset=0):
    cfg = A.POLICIES[ptype]
    now = int(time.time())
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, test_mode)
               VALUES (?, ?, ?, ?, 2, 2, ?, ?, ?, 0, 0, 'active', ?, ?, 0)""",
            (player, "LIM%d" % player, ptype, cfg["message"], now - 3 * 86400, _cutoff() + end_offset, cfg["max_claims"],
             cfg["hours"], now - 3 * 86400))
    conn.close()
    return cur.lastrowid


def _claim(policy_id, player, status):
    conn = A.db()
    with conn:
        conn.execute("INSERT INTO claims (policy_id, player_id, event_text, status, created_at, source) VALUES (?, ?, 'x', ?, ?, 'manual')",
                     (policy_id, player, status, int(time.time())))
    conn.close()


def _set_claim_status(policy_id, status):
    conn = A.db()
    with conn:
        conn.execute("UPDATE claims SET status = ? WHERE policy_id = ?", (status, policy_id))
    conn.close()


def _refunds(policy_id):
    conn = A.db()
    rows = [dict(r) for r in conn.execute("SELECT * FROM policy_refunds WHERE policy_id = ?", (policy_id,))]
    conn.close()
    return rows


def _customer_refunds(player):
    conn = A.db()
    rows = [dict(r) for r in conn.execute("SELECT * FROM policy_refunds WHERE CAST(player_id AS TEXT) = ? ORDER BY id",
                                          (str(player),))]
    conn.close()
    return rows


def _counted(player):
    return [r for r in _customer_refunds(player) if r["status"] in ("eligible", "paid")]


def _audit(policy_id):
    conn = A.db()
    rows = [r["action"] for r in conn.execute("SELECT action FROM policy_refund_audit WHERE policy_id = ? ORDER BY id", (policy_id,))]
    conn.close()
    return rows


def _insert_legacy_refund(policy_id, player, status="eligible"):
    """Simulate a refund row queued before the one-per-customer limit existed."""
    conn = A.db()
    with conn:
        cur = conn.execute("""INSERT INTO policy_refunds (policy_id, player_id, player_name, policy_type, amount_xanax, status,
                              reason, created_at) VALUES (?, ?, ?, 'fulljump', 2, ?, 'legacy', ?)""",
                           (policy_id, str(player), "LIM%d" % player, status, int(time.time())))
    conn.close()
    return cur.lastrowid


def test_first_eligible_policy_gets_one_refund():
    pl = _player()
    pol = _policy(pl)
    A.sweep_happy_jump_refunds()
    rows = _refunds(pol)
    assert len(rows) == 1 and rows[0]["status"] == "eligible"
    A.sweep_happy_jump_refunds()
    assert len(_refunds(pol)) == 1
    conn = A.db()
    try:
        assert A.customer_happy_jump_refund(conn, pl)["id"] == rows[0]["id"]
        assert A.customer_happy_jump_refund(conn, str(pl))["id"] == rows[0]["id"]
    finally:
        conn.close()


def test_second_policy_not_queued_while_first_eligible():
    pl = _player()
    p1 = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert len(_refunds(p1)) == 1
    p2 = _policy(pl)
    A.sweep_happy_jump_refunds()
    A.sweep_happy_jump_refunds()
    assert _refunds(p2) == []
    assert len(_counted(pl)) == 1
    # t478u: the second Happy Jump policy is a repeat purchase, so it is skipped as a repeat customer (recorded once)
    assert _audit(p2) == ["skipped_repeat"]


def test_second_policy_not_queued_after_first_paid(client, owner_headers):
    pl = _player()
    p1 = _policy(pl)
    A.sweep_happy_jump_refunds()
    rid = _refunds(p1)[0]["id"]
    assert client.post("/api/admin/refunds/%d/pay" % rid, headers=owner_headers).status_code == 200
    p2 = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert _refunds(p2) == []
    assert [r["status"] for r in _customer_refunds(pl)] == ["paid"]


def test_two_policies_same_customer_same_pass_queue_one():
    pl = _player()
    p1 = _policy(pl)
    p2 = _policy(pl)
    p3 = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert len(_refunds(p1)) == 1          # lowest policy id wins
    assert _refunds(p2) == [] and _refunds(p3) == []
    assert len(_counted(pl)) == 1


def test_different_customers_each_get_their_own_refund():
    a, b = _player(), _player()
    pa, pb = _policy(a), _policy(b)
    A.sweep_happy_jump_refunds()
    assert len(_refunds(pa)) == 1 and len(_refunds(pb)) == 1


def test_voided_refund_does_not_use_up_the_customers_one_refund():
    pl = _player()
    p1 = _policy(pl)
    A.sweep_happy_jump_refunds()
    rid = _refunds(p1)[0]["id"]
    assert A.resolve_hj_refund(rid, "void", "owner choice")[0]
    conn = A.db()
    try:
        # a voided refund still does not count toward the one-per-customer limit
        assert A.customer_happy_jump_refund(conn, pl) is None
    finally:
        conn.close()
    # t478u: but a later Happy Jump policy is a repeat purchase, and only first-time customers qualify
    p2 = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert _refunds(p2) == []
    assert _counted(pl) == []
    assert _audit(p2) == ["skipped_repeat"]


def test_auto_voided_refund_does_not_use_up_the_refund_but_restore_respects_limit():
    pl = _player()
    p1 = _policy(pl)
    A.sweep_happy_jump_refunds()
    r1 = _refunds(p1)[0]["id"]
    _claim(p1, pl, "needs_review")
    A.sweep_happy_jump_refunds()
    assert _refunds(p1)[0]["status"] == "voided"
    conn = A.db()
    try:
        assert A.customer_happy_jump_refund(conn, pl) is None   # the auto-voided refund does not count
    finally:
        conn.close()
    # t478u: a later policy is a repeat purchase, so it does not qualify (first-time customers only)
    p2 = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert _refunds(p2) == []
    # if the claim on p1 is later denied, p1's refund IS restored (first-time policy, no other counted refund)
    _set_claim_status(p1, "rejected")
    A.sweep_happy_jump_refunds()
    assert _refunds(p1)[0]["status"] == "eligible"
    assert len(_counted(pl)) == 1 and _counted(pl)[0]["id"] == r1


def test_restore_still_works_when_customer_has_no_other_refund():
    pl = _player()
    p1 = _policy(pl)
    A.sweep_happy_jump_refunds()
    _claim(p1, pl, "needs_review")
    A.sweep_happy_jump_refunds()
    assert _refunds(p1)[0]["status"] == "voided"
    _set_claim_status(p1, "rejected")
    A.sweep_happy_jump_refunds()
    assert _refunds(p1)[0]["status"] == "eligible"


def test_pay_blocked_when_customer_already_paid_another_refund(client, owner_headers):
    pl = _player()
    p1, p2 = _policy(pl), _policy(pl)
    r1 = _insert_legacy_refund(p1, pl, "paid")
    r2 = _insert_legacy_refund(p2, pl, "eligible")
    r = client.post("/api/admin/refunds/%d/pay" % r2, headers=owner_headers)
    assert r.status_code == 409
    err = r.get_json()["error"]
    assert ("Happy Jump refund #%d cannot be marked paid" % r2) in err
    assert ("already received Happy Jump refund #%d (policy #%d)" % (r1, p1)) in err
    assert "only once" in err and str(pl) in err
    assert _refunds(p2)[0]["status"] == "eligible"
    # CLI path is blocked the same way
    ok, msg, _ = A.resolve_hj_refund(r2, "pay", None, by="cli")
    assert not ok and "only once" in msg
    # the owner can still void the duplicate
    assert client.post("/api/admin/refunds/%d/void" % r2, headers=owner_headers).status_code == 200
    assert _refunds(p2)[0]["status"] == "voided"


def test_paying_one_legacy_duplicate_voids_the_other_eligible(client, owner_headers):
    pl = _player()
    p1, p2 = _policy(pl), _policy(pl)
    r1 = _insert_legacy_refund(p1, pl, "eligible")
    r2 = _insert_legacy_refund(p2, pl, "eligible")
    d = client.get("/api/admin/refunds?status=eligible", headers=owner_headers).get_json()
    rows = {x["id"]: x for x in d["refunds"]}
    assert ("refund #%d" % r2) in rows[r1]["limit_note"] and "only once" in rows[r1]["limit_note"]
    assert any(x["player_id"] == str(pl) and x["counted_refunds"] == 2 for x in d["duplicate_customers"])
    assert client.post("/api/admin/refunds/%d/pay" % r1, headers=owner_headers).status_code == 200
    assert _refunds(p1)[0]["status"] == "paid"
    other = _refunds(p2)[0]
    assert other["status"] == "voided" and other["resolved_by"] == "system" and "one per customer" in other["note"]
    assert "voided" in _audit(p2)


def test_list_flags_eligible_refund_for_customer_already_paid(client, owner_headers):
    pl = _player()
    p1, p2 = _policy(pl), _policy(pl)
    r1 = _insert_legacy_refund(p1, pl, "paid")
    r2 = _insert_legacy_refund(p2, pl, "eligible")
    d = client.get("/api/admin/refunds?status=all", headers=owner_headers).get_json()
    rows = {x["id"]: x for x in d["refunds"]}
    # t478u: p2 is a repeat purchase, so the repeat-customer note is shown on the eligible row
    assert rows[r2]["limit_note"] == ("Repeat customer: only first-time customers qualify for the free Happy Jump refund "
                                      "(earlier policy #%d, Happy Jump Protection). Void this refund instead." % p1)
    assert rows[r2]["first_time_customer"] is False and rows[r1]["first_time_customer"] is True
    assert rows[r1]["limit_note"] is None


def test_normal_rows_have_no_limit_note(client, owner_headers):
    pl = _player()
    p1 = _policy(pl)
    A.sweep_happy_jump_refunds()
    d = client.get("/api/admin/refunds?status=eligible", headers=owner_headers).get_json()
    row = [x for x in d["refunds"] if x["policy_id"] == p1][0]
    assert row["limit_note"] is None


def test_manual_end_coverage_does_not_queue_second_refund(client, owner_headers):
    pl = _player()
    p1 = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert len(_refunds(p1)) == 1
    p2 = _policy(pl, end_offset=5 * 86400)   # still open
    r = client.post("/api/admin/policies/%d/end-coverage" % p2, headers=owner_headers, json={"reason": "test"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["hj_refund_queued"] is False
    assert _refunds(p2) == []


def test_startup_safe_with_existing_duplicates_and_no_unique_index():
    pl = _player()
    p1, p2 = _policy(pl), _policy(pl)
    _insert_legacy_refund(p1, pl, "paid")
    _insert_legacy_refund(p2, pl, "paid")
    A.init_db()   # must not fail
    conn = A.db()
    try:
        idx = {r["name"]: r["unique"] for r in conn.execute("PRAGMA index_list(policy_refunds)")}
        assert idx.get("idx_policy_refunds_player") == 0
        dups = A._hj_duplicate_customers(conn)
    finally:
        conn.close()
    assert any(x["player_id"] == str(pl) for x in dups)
    A.sweep_happy_jump_refunds()
    assert len(_customer_refunds(pl)) == 2


def test_concurrent_sweeps_queue_only_one(tmp_path):
    import threading
    pl = _player()
    for _ in range(4):
        _policy(pl)
    errs = []

    def run():
        try:
            A.sweep_happy_jump_refunds()
        except Exception as e:   # pragma: no cover
            errs.append(e)
    ts = [threading.Thread(target=run) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errs
    assert len(_counted(pl)) == 1


def test_dashboard_text_mentions_one_refund_per_customer():
    import os
    html = open(os.path.join(os.path.dirname(A.__file__), "index.html"), encoding="utf-8").read()
    assert "once coverage ends. Only first-time customers qualify, and each customer can get this refund only once. Nothing is sent automatically" in html
    js = open(os.path.join(os.path.dirname(A.__file__), "static", "app.js"), encoding="utf-8").read()
    assert "r.limit_note" in js
