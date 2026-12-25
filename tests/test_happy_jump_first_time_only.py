"""t478u: the free Happy Jump (no-OD) refund is for first-time customers only; repeat customers do not qualify.
Tracking separates first-time free Happy Jump refunds from repeat-customer Happy Jump policies."""
import os
import subprocess
import sys
import time

from conftest import A

_seq = [7960000]


def _cutoff():
    conn = A.db()
    try:
        return int(A.get_setting(conn, "happy_jump_refund_cutoff_ts"))
    finally:
        conn.close()


def _player():
    _seq[0] += 1
    return _seq[0]


def _policy(player, ptype="fulljump", status="active", paid=True, paid_offset=-3 * 86400, end_offset=0,
            test_mode=0, refund_status=None, replaced=0):
    cfg = A.POLICIES[ptype]
    now = int(time.time())
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, test_mode, refund_status, replaced)
               VALUES (?, ?, ?, ?, 2, 2, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?)""",
            (player, "FT%d" % player, ptype, cfg["message"], now + paid_offset, _cutoff() + end_offset, cfg["max_claims"],
             status, cfg["hours"], (now + paid_offset) if paid else None, test_mode, refund_status, replaced))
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


def _audit(policy_id):
    conn = A.db()
    rows = [(r["action"], r["note"]) for r in conn.execute(
        "SELECT action, note FROM policy_refund_audit WHERE policy_id = ? ORDER BY id", (policy_id,))]
    conn.close()
    return rows


def _first_time(player, policy_id):
    conn = A.db()
    try:
        return A.is_first_time_customer_for_policy(conn, player, policy_id)
    finally:
        conn.close()


def _insert_legacy_refund(policy_id, player, status="eligible"):
    conn = A.db()
    with conn:
        cur = conn.execute("""INSERT INTO policy_refunds (policy_id, player_id, player_name, policy_type, amount_xanax, status,
                              reason, created_at) VALUES (?, ?, ?, 'fulljump', 2, ?, 'legacy', ?)""",
                           (policy_id, str(player), "FT%d" % player, status, int(time.time())))
    conn.close()
    return cur.lastrowid


def _cli(*args):
    return subprocess.run([sys.executable, str(A.__file__)] + list(args), capture_output=True, text=True,
                          env=dict(os.environ), timeout=60)


def _list(client, owner_headers, status="all"):
    r = client.get("/api/admin/refunds?status=" + status, headers=owner_headers)
    assert r.status_code == 200
    return r.get_json()


# ---------------------------------------------------------------- first-time customers qualify

def test_true_first_time_customer_gets_one_refund_and_can_be_paid(client, owner_headers):
    pl = _player()
    pol = _policy(pl)
    assert _first_time(pl, pol)
    A.sweep_happy_jump_refunds()
    rows = _refunds(pol)
    assert len(rows) == 1 and rows[0]["status"] == "eligible"
    d = _list(client, owner_headers)
    row = [x for x in d["refunds"] if x["policy_id"] == pol][0]
    assert row["first_time_customer"] is True and row["customer_type"] == "first_time"
    assert row["customer_type_label"] == "First-time"
    assert row["refund_category"] == "free_happy_jump_first_time"
    assert row["prior_policy_count"] == 0 and row["prior_policy_id"] is None
    assert row["limit_note"] is None
    r = client.post("/api/admin/refunds/%d/pay" % rows[0]["id"], headers=owner_headers)
    assert r.status_code == 200
    assert _refunds(pol)[0]["status"] == "paid"


def test_first_fulljump_still_qualifies_when_customer_buys_again_later():
    pl = _player()
    p1 = _policy(pl, paid_offset=-5 * 86400)
    p2 = _policy(pl, ptype="xanax1", status="expired", paid_offset=-2 * 86400)
    p3 = _policy(pl, paid_offset=-1 * 86400)
    assert _first_time(pl, p1)
    assert not _first_time(pl, p2) and not _first_time(pl, p3)
    A.sweep_happy_jump_refunds()
    assert len(_refunds(p1)) == 1 and _refunds(p1)[0]["status"] == "eligible"
    assert _refunds(p3) == []
    assert [a for a, _ in _audit(p3)] == ["skipped_repeat"]


def test_unpaid_pending_test_and_rejected_earlier_policies_do_not_disqualify():
    for kind in ("pending", "unpaid", "test", "rejected", "rejected_refunded"):
        pl = _player()
        if kind == "pending":
            _policy(pl, ptype="xanax1", status="pending", paid=False, paid_offset=-9 * 86400)
        elif kind == "unpaid":
            _policy(pl, ptype="monthly", status="unpaid", paid=False, paid_offset=-9 * 86400)
        elif kind == "test":
            _policy(pl, ptype="weekprot", status="expired", paid_offset=-9 * 86400, test_mode=1)
        elif kind == "rejected":
            _policy(pl, ptype="xanax1", status="rejected", paid_offset=-9 * 86400)
        else:
            _policy(pl, ptype="ecstasy", status="rejected", paid_offset=-9 * 86400, refund_status="refunded")
        hj = _policy(pl)
        assert _first_time(pl, hj), kind
        A.sweep_happy_jump_refunds()
        assert len(_refunds(hj)) == 1, kind


# ---------------------------------------------------------------- repeat customers do not qualify

def test_repeat_customer_with_earlier_other_policy_gets_no_refund():
    for ptype in ("xanax1", "ecstasy", "stackcat", "weekprot", "weekess", "monthly"):
        pl = _player()
        earlier = _policy(pl, ptype=ptype, status="expired", paid_offset=-10 * 86400)
        hj = _policy(pl)
        assert not _first_time(pl, hj), ptype
        A.sweep_happy_jump_refunds()
        A.sweep_happy_jump_refunds()
        assert _refunds(hj) == [], ptype
        audit = _audit(hj)
        assert [a for a, _ in audit] == ["skipped_repeat"], ptype
        assert ("earlier policy #%d, %s" % (earlier, A.policy_display_name(ptype))) in audit[0][1]
        assert "only first-time customers" in audit[0][1]


def test_earlier_replaced_policy_makes_customer_repeat():
    pl = _player()
    _policy(pl, ptype="weekess", status="replaced", replaced=1, paid_offset=-8 * 86400)
    hj = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert _refunds(hj) == []


def test_second_fulljump_not_refunded_when_first_fulljump_had_claim_or_was_before_cutoff():
    # first Happy Jump had an overdose claim
    pl = _player()
    first = _policy(pl, status="expired", paid_offset=-10 * 86400)
    _claim(first, pl, "paid")
    second = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert _refunds(first) == [] and _refunds(second) == []
    assert [a for a, _ in _audit(second)] == ["skipped_repeat"]

    # first Happy Jump expired before the refund cutoff (never queued)
    pl = _player()
    _policy(pl, status="expired", paid_offset=-30 * 86400, end_offset=-20 * 86400)
    second = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert _refunds(second) == []

    # first Happy Jump refund was voided by the owner
    pl = _player()
    first = _policy(pl, paid_offset=-10 * 86400)
    A.sweep_happy_jump_refunds()
    rid = _refunds(first)[0]["id"]
    assert A.resolve_hj_refund(rid, "void", "owner")[0]
    second = _policy(pl)
    A.sweep_happy_jump_refunds()
    assert _refunds(second) == []
    assert _refunds(first)[0]["status"] == "voided"


def test_same_paid_time_lower_policy_id_is_the_first_purchase():
    pl = _player()
    p1 = _policy(pl, ptype="xanax1", status="expired", paid_offset=-4 * 86400)
    p2 = _policy(pl, paid_offset=-4 * 86400)
    assert _first_time(pl, p1) and not _first_time(pl, p2)
    A.sweep_happy_jump_refunds()
    assert _refunds(p2) == []


def test_repeat_customer_auto_voided_refund_is_not_restored():
    pl = _player()
    _policy(pl, ptype="monthly", status="expired", paid_offset=-10 * 86400)
    hj = _policy(pl)
    rid = _insert_legacy_refund(hj, pl)
    _claim(hj, pl, "needs_review")
    A.sweep_happy_jump_refunds()
    assert _refunds(hj)[0]["status"] == "voided"
    _set_claim_status(hj, "rejected")
    A.sweep_happy_jump_refunds()
    assert _refunds(hj)[0]["status"] == "voided" and _refunds(hj)[0]["id"] == rid


# ---------------------------------------------------------------- legacy rows for repeat customers

def test_legacy_eligible_repeat_customer_row_flagged_and_pay_blocked(client, owner_headers):
    pl = _player()
    earlier = _policy(pl, ptype="xanax1", status="expired", paid_offset=-10 * 86400)
    hj = _policy(pl)
    rid = _insert_legacy_refund(hj, pl, "eligible")
    d = _list(client, owner_headers)
    row = [x for x in d["refunds"] if x["id"] == rid][0]
    assert row["first_time_customer"] is False and row["customer_type"] == "repeat"
    assert row["customer_type_label"] == "Repeat customer"
    assert row["prior_policy_id"] == earlier and row["prior_policy_type"] == "xanax1"
    assert row["prior_policy_count"] == 1
    assert row["limit_note"] == ("Repeat customer: only first-time customers qualify for the free Happy Jump refund "
                                 "(earlier policy #%d, Single Xanax). Void this refund instead." % earlier)
    r = client.post("/api/admin/refunds/%d/pay" % rid, headers=owner_headers)
    assert r.status_code == 409
    err = r.get_json()["error"]
    assert ("Happy Jump refund #%d cannot be marked paid" % rid) in err
    assert ("FT%d [%d] is a repeat customer (earlier policy #%d, Single Xanax)" % (pl, pl, earlier)) in err
    assert "Only first-time customers qualify" in err and "Void this refund instead." in err
    assert _refunds(hj)[0]["status"] == "eligible"
    c = _cli("refund-pay", str(rid))
    assert c.returncode == 1 and "is a repeat customer" in c.stdout
    assert _refunds(hj)[0]["status"] == "eligible"
    assert client.post("/api/admin/refunds/%d/void" % rid, headers=owner_headers).status_code == 200
    assert _refunds(hj)[0]["status"] == "voided"


def test_legacy_paid_repeat_customer_row_is_left_alone(client, owner_headers):
    pl = _player()
    _policy(pl, ptype="monthly", status="expired", paid_offset=-10 * 86400)
    hj = _policy(pl)
    rid = _insert_legacy_refund(hj, pl, "paid")
    A.init_db()
    A.sweep_happy_jump_refunds()
    row = _refunds(hj)[0]
    assert row["id"] == rid and row["status"] == "paid"
    d = _list(client, owner_headers)
    out = [x for x in d["refunds"] if x["id"] == rid][0]
    assert out["customer_type"] == "repeat" and out["limit_note"] is None


def test_startup_safe_with_legacy_repeat_customer_rows():
    pl = _player()
    _policy(pl, ptype="weekprot", status="expired", paid_offset=-10 * 86400)
    hj = _policy(pl)
    _insert_legacy_refund(hj, pl, "eligible")
    A.init_db()
    A.init_db()
    assert _refunds(hj)[0]["status"] == "eligible"


# ---------------------------------------------------------------- tracking summary

def test_tracking_summary_separates_first_time_and_repeat(client, owner_headers):
    before = _list(client, owner_headers)["customer_tracking"]
    ft_pl = _player()
    ft = _policy(ft_pl)
    rep_pl = _player()
    _policy(rep_pl, ptype="xanax1", status="expired", paid_offset=-10 * 86400)
    rep = _policy(rep_pl)
    A.sweep_happy_jump_refunds()
    assert len(_refunds(ft)) == 1 and _refunds(ft) == _refunds(ft)
    mid = _list(client, owner_headers)["customer_tracking"]
    assert mid["first_time_refunds"]["eligible"] == before["first_time_refunds"]["eligible"] + 1
    assert mid["first_time_refunds"]["eligible_xanax"] == before["first_time_refunds"]["eligible_xanax"] + 2
    assert mid["repeat_customers"]["happy_jump_policies"] == before["repeat_customers"]["happy_jump_policies"] + 1
    rid = _refunds(ft)[0]["id"]
    assert client.post("/api/admin/refunds/%d/pay" % rid, headers=owner_headers).status_code == 200
    legacy_pl = _player()
    _policy(legacy_pl, ptype="monthly", status="expired", paid_offset=-10 * 86400)
    legacy_hj = _policy(legacy_pl)
    _insert_legacy_refund(legacy_hj, legacy_pl, "eligible")
    after = _list(client, owner_headers)["customer_tracking"]
    assert after["first_time_refunds"]["paid"] == before["first_time_refunds"]["paid"] + 1
    assert after["first_time_refunds"]["paid_xanax"] == before["first_time_refunds"]["paid_xanax"] + 2
    assert after["first_time_refunds"]["eligible"] == before["first_time_refunds"]["eligible"]
    assert after["repeat_customers"]["happy_jump_policies"] == before["repeat_customers"]["happy_jump_policies"] + 2
    assert after["repeat_customers"]["legacy_refund_rows"]["eligible"] == \
        before["repeat_customers"]["legacy_refund_rows"]["eligible"] + 1
    assert after["repeat_customers"]["legacy_refund_rows"]["total"] == \
        before["repeat_customers"]["legacy_refund_rows"]["total"] + 1


def test_dashboard_shows_customer_type_badge_and_tracking():
    js = open(os.path.join(os.path.dirname(A.__file__), "static", "app.js"), encoding="utf-8").read()
    assert "hjCustomerTrackingText(d.customer_tracking)" in js
    assert "First-time customer free Happy Jump refunds: " in js
    assert "Repeat-customer Happy Jump policies (not eligible for the refund): " in js
    assert "r.customer_type_label" in js
    html = open(os.path.join(os.path.dirname(A.__file__), "index.html"), encoding="utf-8").read()
    assert "Only first-time customers qualify, and each customer can get this refund only once." in html
