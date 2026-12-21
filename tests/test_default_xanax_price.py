"""t442u: configured default Xanax price ($820,000 per Xanax until further notice) recorded automatically on
paid claims and paid Happy Jump refunds, with manual per-claim override, easy reconfiguration, and idempotent
backfill of unpriced paid refunds that never overwrites recorded prices."""
import time

import pytest

from conftest import A

NOW = int(time.time())
_seq = [9740000]


def _clear_setting():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM settings WHERE key = 'xanax_price_usd'")
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _clear_setting()
    yield
    _clear_setting()


def _policy(ptype="fulljump"):
    _seq[0] += 1
    pid = _seq[0]
    cfg = A.POLICIES[ptype]
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, multiplier, test_mode)
               VALUES (?, 'P', ?, ?, ?, ?, ?, ?, ?, 0, 0, 'active', ?, ?, 1, 0)""",
            (pid, ptype, cfg["message"], cfg["base"], cfg["base"], NOW - 7200, NOW + 3600, cfg["max_claims"],
             cfg["hours"], NOW - 7100))
        rid = cur.lastrowid
    conn.close()
    return rid, pid


def _pending_claim(policy_id, pid, payout=10):
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, payout)
               VALUES (?, ?, 'OD', 'pending', ?, ?)""", (policy_id, pid, NOW - 600, payout))
        cid = cur.lastrowid
    conn.close()
    return cid


def _claim(cid):
    conn = A.db()
    r = dict(conn.execute("SELECT * FROM claims WHERE id = ?", (cid,)).fetchone())
    conn.close()
    return r


def _pay(cid):
    conn = A.db()
    try:
        with conn:
            return A.action_pay_claim(conn, cid, NOW - 10)
    finally:
        conn.close()


def _refund(policy_id, pid, amount=2, status="eligible", price=None, source=None, resolved_at=None):
    usd = amount * price if price is not None else None
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policy_refunds (policy_id, player_id, player_name, policy_type, amount_xanax, status, reason,
               created_at, resolved_at, resolved_by, xanax_price_usd, usd_value, price_source, price_recorded_at)
               VALUES (?, ?, 'P', 'fulljump', ?, ?, 'Happy Jump coverage ended', ?, ?, ?, ?, ?, ?, ?)""",
            (policy_id, str(pid), amount, status, NOW - 300, resolved_at,
             "owner" if status in ("paid", "voided") else None, price, usd, source,
             resolved_at if usd is not None else None))
        rid = cur.lastrowid
    conn.close()
    return rid


def _refund_row(rid):
    conn = A.db()
    r = dict(conn.execute("SELECT * FROM policy_refunds WHERE id = ?", (rid,)).fetchone())
    conn.close()
    return r


def _set_setting(value):
    conn = A.db()
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('xanax_price_usd', ?)", (value,))
    conn.close()


def test_default_constant_is_820000():
    assert A.DEFAULT_XANAX_PRICE_USD == 820000
    assert A.configured_xanax_price() == 820000


def test_claim_paid_gets_820000_automatically_without_market_lookup(monkeypatch):
    monkeypatch.setattr(A, "fetch_xanax_price", lambda *a, **k: None)
    pol, pid = _policy("xanax1")
    cid = _pending_claim(pol, pid, payout=10)
    ok, msg = _pay(cid)
    assert ok, msg
    r = _claim(cid)
    assert r["status"] == "paid"
    assert r["xanax_price_usd"] == 820000 and r["usd_value"] == 10 * 820000
    assert r["price_source"] == "default" and r["price_recorded_at"]


def test_claim_paid_uses_configured_price_even_when_market_differs(monkeypatch):
    monkeypatch.setattr(A, "fetch_xanax_price", lambda *a, **k: 850000)
    pol, pid = _policy("xanax1")
    cid = _pending_claim(pol, pid, payout=3)
    assert _pay(cid)[0]
    r = _claim(cid)
    assert r["xanax_price_usd"] == 820000 and r["usd_value"] == 3 * 820000


def test_refund_paid_gets_820000_automatically(monkeypatch):
    monkeypatch.setattr(A, "fetch_xanax_price", lambda *a, **k: None)
    pol, pid = _policy()
    rid = _refund(pol, pid, amount=2)
    ok, msg, row = A.resolve_hj_refund(rid, "pay", now=NOW - 10)
    assert ok, msg
    assert row["xanax_price_usd"] == 820000 and row["usd_value"] == 2 * 820000 and row["price_source"] == "default"


def test_manual_per_claim_override_still_honored(client, owner_headers):
    pol, pid = _policy("xanax1")
    cid = _pending_claim(pol, pid, payout=4)
    assert _pay(cid)[0]
    assert _claim(cid)["xanax_price_usd"] == 820000
    rr = client.post(f"/api/admin/claims/{cid}/price", json={"price": 900000}, headers=owner_headers)
    assert rr.status_code == 200, rr.get_json()
    r = _claim(cid)
    assert r["xanax_price_usd"] == 900000 and r["usd_value"] == 4 * 900000 and r["price_source"] == "manual"
    # later automatic pricing / backfill / restarts never overwrite the manual price
    A.init_db()
    A.init_db()
    r = _claim(cid)
    assert r["xanax_price_usd"] == 900000 and r["price_source"] == "manual"
    # CLI path
    conn = A.db()
    try:
        with conn:
            ok, _ = A.action_set_claim_price(conn, cid, "750,000", NOW)
    finally:
        conn.close()
    assert ok and _claim(cid)["xanax_price_usd"] == 750000


def test_reconfigure_via_setting_and_constant(monkeypatch):
    _set_setting("830000")
    assert A.configured_xanax_price() == 830000
    pol, pid = _policy("xanax1")
    cid = _pending_claim(pol, pid, payout=2)
    assert _pay(cid)[0]
    assert _claim(cid)["xanax_price_usd"] == 830000 and _claim(cid)["usd_value"] == 2 * 830000
    pol2, pid2 = _policy()
    rid = _refund(pol2, pid2, amount=2)
    assert A.resolve_hj_refund(rid, "pay", now=NOW - 10)[0]
    assert _refund_row(rid)["xanax_price_usd"] == 830000 and _refund_row(rid)["usd_value"] == 2 * 830000

    # changing the setting does not rewrite prices already recorded
    _set_setting("800000")
    assert _claim(cid)["xanax_price_usd"] == 830000

    _clear_setting()
    monkeypatch.setattr(A, "DEFAULT_XANAX_PRICE_USD", 815000)
    assert A.configured_xanax_price() == 815000
    cid2 = _pending_claim(pol, pid, payout=1)
    assert _pay(cid2)[0]
    assert _claim(cid2)["xanax_price_usd"] == 815000


@pytest.mark.parametrize("bad", ["", "abc", "0", "-5", "999999999", None])
def test_invalid_setting_falls_back_to_default(bad):
    _set_setting(bad)
    assert A.configured_xanax_price() == 820000


def test_backfill_unpriced_paid_refund_without_priced_claim_uses_default_idempotently():
    pol, pid = _policy()
    rid = _refund(pol, pid, amount=2, status="paid", resolved_at=NOW - 100)
    # a refund that already has an explicit price must be preserved
    pol2, pid2 = _policy()
    rid_keep = _refund(pol2, pid2, amount=2, status="paid", price=910000, source="manual", resolved_at=NOW - 90)
    conn = A.db()
    with conn:
        # make sure no priced paid claim exists anywhere that the nearest-price lookup could borrow from
        saved = conn.execute("SELECT id, xanax_price_usd FROM claims WHERE xanax_price_usd IS NOT NULL").fetchall()
        conn.execute("UPDATE claims SET xanax_price_usd = NULL WHERE xanax_price_usd IS NOT NULL")
    conn.close()
    try:
        A.init_db()
        r = _refund_row(rid)
        assert r["xanax_price_usd"] == 820000 and r["usd_value"] == 2 * 820000 and r["price_source"] == "backfill"
        k = _refund_row(rid_keep)
        assert k["xanax_price_usd"] == 910000 and k["usd_value"] == 2 * 910000 and k["price_source"] == "manual"
        A.init_db()
        assert _refund_row(rid) == r
        assert _refund_row(rid_keep) == k
    finally:
        conn = A.db()
        with conn:
            for s in saved:
                conn.execute("UPDATE claims SET xanax_price_usd = ? WHERE id = ?", (s["xanax_price_usd"], s["id"]))
        conn.close()


def test_owner_stats_counts_default_priced_refund_in_tracker_only():
    conn = A.db()
    base = A.owner_stats(conn, NOW)
    base_uw = A.uw_claims(conn, NOW)["totals"]
    base_daily = A.daily_summary_data(conn, NOW)
    conn.close()
    pol, pid = _policy()
    rid = _refund(pol, pid, amount=2)
    assert A.resolve_hj_refund(rid, "pay", now=NOW - 10)[0]
    conn = A.db()
    st = A.owner_stats(conn, NOW)
    uw = A.uw_claims(conn, NOW)["totals"]
    daily = A.daily_summary_data(conn, NOW)
    conn.close()
    assert st["refunds_paid_count"] == base["refunds_paid_count"] + 1
    assert st["usd_paid_priced"] == base["usd_paid_priced"] + 2 * 820000
    # t457u: paid Happy Jump refunds are also counted as claim payments in underwriting and daily summary
    assert uw["paid_count"] == base_uw["paid_count"] + 1 and uw["paid_xanax"] == base_uw["paid_xanax"] + 2
    assert daily["claims_paid"] == base_daily["claims_paid"] + 1


def test_init_db_backfills_three_unpriced_paid_rows_totalling_six_xanax(client, owner_headers):
    """t446u: live dashboard showed "$ equivalent $0 - 3 claims unpriced (6 Xanax)"; after init_db the $ equivalent
    must be 6 x $820,000 = $4,920,000 with nothing left unpriced."""
    conn = A.db()
    with conn:
        # start from a clean slate for the whole stats population so the totals are exact
        conn.execute("DELETE FROM policy_refund_audit")
        conn.execute("DELETE FROM policy_refunds")
        conn.execute("DELETE FROM referral_rewards")
        conn.execute("DELETE FROM claims")
    base_others = None
    conn.close()

    pol, pid = _policy("xanax1")
    conn = A.db()
    with conn:
        ids = []
        for payout in (2, 2):
            cur = conn.execute(
                """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, paid_at, payout)
                   VALUES (?, ?, 'OD', 'paid', ?, ?, ?)""", (pol, pid, NOW - 900, NOW - 800, payout))
            ids.append(cur.lastrowid)
    conn.close()
    pol2, pid2 = _policy()
    rid = _refund(pol2, pid2, amount=2, status="paid", resolved_at=NOW - 100)

    # simulate the pre-fix state as seen on the live dashboard
    conn = A.db()
    st0 = A.owner_stats(conn, NOW)
    conn.close()
    assert st0["xanax_paid_total"] == 6 and st0["usd_paid_priced"] == 0
    assert st0["paid_claims_unpriced"] == 3 and st0["xanax_paid_unpriced"] == 6

    A.init_db()
    rr = client.get("/api/admin/stats", headers=owner_headers)
    assert rr.status_code == 200
    st = rr.get_json()
    assert st["usd_paid_priced"] == 4_920_000
    assert st["paid_claims_unpriced"] == 0 and st["xanax_paid_unpriced"] == 0
    for cid in ids:
        c = _claim(cid)
        assert c["xanax_price_usd"] == 820000 and c["usd_value"] == 2 * 820000 and c["price_source"] == "backfill"
    rf = _refund_row(rid)
    assert rf["xanax_price_usd"] == 820000 and rf["usd_value"] == 2 * 820000 and rf["price_source"] == "backfill"

    # idempotent
    snapshot = [_claim(c) for c in ids] + [_refund_row(rid)]
    A.init_db()
    A.init_db()
    assert [_claim(c) for c in ids] + [_refund_row(rid)] == snapshot

    # a manual price recorded elsewhere must survive the backfill
    pol3, pid3 = _policy("xanax1")
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, paid_at, payout,
               xanax_price_usd, usd_value, price_source, price_recorded_at)
               VALUES (?, ?, 'OD', 'paid', ?, ?, 1, 900000, 900000, 'manual', ?)""", (pol3, pid3, NOW - 900, NOW - 800, NOW - 800))
        manual_id = cur.lastrowid
    conn.close()

    A.init_db()
    rr = client.get("/api/admin/stats", headers=owner_headers)
    assert rr.status_code == 200
    st = rr.get_json()
    assert st["usd_paid_priced"] == 4_920_000 + 900000
    assert st["paid_claims_unpriced"] == 0
    assert st["xanax_paid_unpriced"] == 0
    for cid in ids:
        c = _claim(cid)
        assert c["xanax_price_usd"] == 820000 and c["usd_value"] == 2 * 820000 and c["price_source"] == "backfill"
    rf = _refund_row(rid)
    assert rf["xanax_price_usd"] == 820000 and rf["usd_value"] == 2 * 820000 and rf["price_source"] == "backfill"
    m = _claim(manual_id)
    assert m["xanax_price_usd"] == 900000 and m["price_source"] == "manual"

    A.init_db()
    m = _claim(manual_id)
    assert m["xanax_price_usd"] == 900000 and m["usd_value"] == 900000 and m["price_source"] == "manual"
    assert [_claim(c) for c in ids] + [_refund_row(rid)] == snapshot


def test_backfill_repairs_missing_usd_value_keeping_recorded_price():
    pol, pid = _policy("xanax1")
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, paid_at, payout,
               xanax_price_usd, usd_value, price_source) VALUES (?, ?, 'OD', 'paid', ?, ?, 3, 870000, NULL, 'torn_api')""",
            (pol, pid, NOW - 900, NOW - 800))
        cid = cur.lastrowid
        # pending claims are not touched
        cur = conn.execute("""INSERT INTO claims (policy_id, player_id, event_text, status, created_at, payout)
                              VALUES (?, ?, 'OD', 'pending', ?, 5)""", (pol, pid, NOW - 100))
        pend = cur.lastrowid
    conn.close()
    A.init_db()
    c = _claim(cid)
    assert c["xanax_price_usd"] == 870000 and c["usd_value"] == 3 * 870000 and c["price_source"] == "torn_api"
    assert _claim(pend)["xanax_price_usd"] is None and _claim(pend)["usd_value"] is None
