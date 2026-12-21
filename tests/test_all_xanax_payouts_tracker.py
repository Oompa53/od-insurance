"""t457u: all paid Xanax payouts (overdose claims, Happy Jump no-OD refunds, and referral
commission/welcome rewards) are counted as claim payments and included across Owner stats,
summary/reserve ledger, underwriting claims/profitability, and daily summary with zero
double-counting and consistent configured Xanax USD pricing."""
import time

import pytest

from conftest import A

NOW = int(time.time())
PID_BASE = 9760000


def _clear():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM policy_refund_audit WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN ? AND ?)", (PID_BASE, PID_BASE + 999))
        conn.execute("DELETE FROM policy_refunds WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN ? AND ?)", (PID_BASE, PID_BASE + 999))
        conn.execute("DELETE FROM referral_rewards WHERE player_id BETWEEN ? AND ?", (PID_BASE, PID_BASE + 999))
        conn.execute("DELETE FROM referral_commissions WHERE referring_id BETWEEN ? AND ? OR referred_id BETWEEN ? AND ?", (PID_BASE, PID_BASE + 999, PID_BASE, PID_BASE + 999))
        conn.execute("DELETE FROM claims WHERE player_id BETWEEN ? AND ?", (PID_BASE, PID_BASE + 999))
        conn.execute("DELETE FROM policies WHERE player_id BETWEEN ? AND ?", (PID_BASE, PID_BASE + 999))
        conn.execute("DELETE FROM settings WHERE key = 'xanax_price_usd'")
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _clear()
    yield
    _clear()


def _add_policy(pid, ptype="fulljump", status="expired", paid_at=None, end_time=None, test_mode=0):
    cfg = A.POLICIES[ptype]
    paid_at = (NOW - 7200) if paid_at is None else paid_at
    end_time = (NOW - 600) if end_time is None else end_time
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent,
               created_at, end_time, max_claims, claims_used, has_overdose_x, status, duration_hours,
               paid_at, multiplier, test_mode)
               VALUES (?, 'PayoutTest', ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, 1, ?)""",
            (pid, ptype, cfg["message"], cfg["base"], cfg["base"], paid_at - 60, end_time,
             cfg["max_claims"], status, cfg["hours"], paid_at, test_mode))
        rid = cur.lastrowid
    conn.close()
    return rid


def _add_claim(policy_id, pid, payout=5, status="pending"):
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, payout)
               VALUES (?, ?, 'OD test', ?, ?, ?)""",
            (policy_id, pid, status, NOW - 500, payout))
        cid = cur.lastrowid
    conn.close()
    return cid


def _add_hj_refund(policy_id, pid, amount=2, status="eligible"):
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policy_refunds (policy_id, player_id, player_name, policy_type, amount_xanax,
               status, reason, created_at)
               VALUES (?, ?, 'PayoutTest', 'fulljump', ?, ?, 'Happy Jump ended', ?)""",
            (policy_id, str(pid), amount, status, NOW - 400))
        rid = cur.lastrowid
    conn.close()
    return rid


def _add_referral_reward(pid, amount=3, kind="commission", status="queued", txn_id=None, paid_at=None, price=None):
    txn_id = txn_id or f"REF-TEST-{pid}-{kind}-{amount}"
    usd = amount * price if price is not None else None
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO referral_rewards (txn_id, kind, player_id, amount_xanax, status, created_at,
               paid_at, xanax_price_usd, usd_value, price_source, price_recorded_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (txn_id, kind, pid, amount, status, NOW - 300, paid_at,
             price, usd, "manual" if price is not None else None, paid_at if usd is not None else None))
        rid = cur.lastrowid
    conn.close()
    return rid


def test_all_three_xanax_payout_sources_counted_across_trackers(client, owner_headers):
    conn = A.db()
    b_stats = A.owner_stats(conn, NOW)
    b_sum = A.summary(conn, NOW)
    b_led = A.reserve_ledger(conn)
    b_uw_c = A.uw_claims(conn, NOW)["totals"]
    b_uw_p = A.uw_profitability(conn, NOW)["totals"]
    b_daily = A.daily_summary_data(conn, NOW)
    conn.close()

    # 1. Paid overdose claim (5 Xanax)
    p1 = _add_policy(PID_BASE + 1, ptype="xanax1", status="active", end_time=NOW + 3600)
    c1 = _add_claim(p1, PID_BASE + 1, payout=5, status="pending")
    conn = A.db()
    with conn:
        ok, msg = A.action_pay_claim(conn, c1, NOW - 100)
    conn.close()
    assert ok, msg

    # 2. Paid Happy Jump no-OD refund (2 Xanax)
    p2 = _add_policy(PID_BASE + 2, ptype="fulljump", status="expired")
    r1 = _add_hj_refund(p2, PID_BASE + 2, amount=2, status="eligible")
    ok, msg, _ = A.resolve_hj_refund(r1, "pay", now=NOW - 80)
    assert ok, msg

    # 3. Paid referral commission (3 Xanax) + paid referral welcome reward (1 Xanax)
    rw1 = _add_referral_reward(PID_BASE + 3, amount=3, kind="commission", status="queued", txn_id="REF-T457-COMM")
    rw2 = _add_referral_reward(PID_BASE + 4, amount=1, kind="welcome", status="queued", txn_id="REF-T457-WELC")
    conn = A.db()
    with conn:
        ok1, m1 = A.action_referral_reward(conn, rw1, "paid", NOW - 60)
        ok2, m2 = A.action_referral_reward(conn, rw2, "paid", NOW - 50)
    conn.close()
    assert ok1, m1
    assert ok2, m2

    # Total new payouts: 4 payouts (1 claim + 1 HJ refund + 2 referral rewards) = 5 + 2 + 3 + 1 = 11 Xanax
    # Premiums received from p1 + p2: xanax1 base + fulljump base
    prem_added = A.POLICIES["xanax1"]["base"] + A.POLICIES["fulljump"]["base"]

    conn = A.db()
    st = A.owner_stats(conn, NOW)
    sm = A.summary(conn, NOW)
    led = A.reserve_ledger(conn)
    uw_c = A.uw_claims(conn, NOW)["totals"]
    uw_p = A.uw_profitability(conn, NOW)["totals"]
    daily = A.daily_summary_data(conn, NOW)
    conn.close()

    # Owner stats tracker
    assert st["claims_paid"] == b_stats["claims_paid"] + 4
    assert st["claims_total"] == b_stats["claims_total"] + 4
    assert st["xanax_paid_total"] == b_stats["xanax_paid_total"] + 11
    assert st["usd_paid_priced"] == b_stats["usd_paid_priced"] + 11 * 820000
    assert st["paid_claims_priced"] == b_stats["paid_claims_priced"] + 4
    assert st["paid_claims_unpriced"] == b_stats["paid_claims_unpriced"]
    assert st["refunds_paid_count"] == b_stats["refunds_paid_count"] + 1
    assert st["refunds_paid_xanax"] == b_stats["refunds_paid_xanax"] + 2
    assert st["referral_rewards_paid_count"] == b_stats["referral_rewards_paid_count"] + 2
    assert st["referral_rewards_paid_xanax"] == b_stats["referral_rewards_paid_xanax"] + 4

    # Summary & Reserve ledger (ZERO double-subtraction of referral rewards!)
    assert sm["xanax_paid_out"] == b_sum["xanax_paid_out"] + 11
    assert led["paid_out"] == b_led["paid_out"] + 11
    assert led["xanax"] == b_led["xanax"] + prem_added - 11
    assert led["referral_rewards_paid"] == b_led["referral_rewards_paid"] + 4
    assert led["hj_refunds_paid"] == b_led["hj_refunds_paid"] + 2

    # Underwriting claims (includes all 3 payout sources)
    assert uw_c["paid_count"] == b_uw_c["paid_count"] + 4
    assert uw_c["paid_xanax"] == b_uw_c["paid_xanax"] + 11

    # Underwriting profitability: claim (5) + HJ refund (2) in paid_claims; welcome (1) in welcome_rewards (NO double-counting!)
    assert uw_p["paid_claims"] == b_uw_p["paid_claims"] + 7
    assert uw_p["welcome_rewards"] == b_uw_p["welcome_rewards"] + 1

    # Daily summary (24h window)
    assert daily["claims_paid"] == b_daily["claims_paid"] + 4
    assert daily["xanax_paid_out"] == b_daily["xanax_paid_out"] + 11

    # HTTP /api/admin/stats matches owner_stats
    resp = client.get("/api/admin/stats", headers=owner_headers)
    assert resp.status_code == 200
    js = resp.get_json()
    assert js["claims_paid"] == st["claims_paid"]
    assert js["xanax_paid_total"] == st["xanax_paid_total"]
    assert js["usd_paid_priced"] == st["usd_paid_priced"]


def test_unpaid_pending_queued_void_and_rejected_payouts_not_counted():
    conn = A.db()
    b_stats = A.owner_stats(conn, NOW)
    b_sum = A.summary(conn, NOW)
    b_uw_c = A.uw_claims(conn, NOW)["totals"]
    b_daily = A.daily_summary_data(conn, NOW)
    conn.close()

    p1 = _add_policy(PID_BASE + 10, ptype="fulljump", status="expired")
    p2 = _add_policy(PID_BASE + 13, ptype="fulljump", status="expired")
    _add_claim(p1, PID_BASE + 10, payout=10, status="pending")
    _add_claim(p1, PID_BASE + 10, payout=8, status="rejected")
    _add_hj_refund(p1, PID_BASE + 10, amount=2, status="eligible")
    r_void = _add_hj_refund(p2, PID_BASE + 13, amount=2, status="eligible")
    assert A.resolve_hj_refund(r_void, "void", now=NOW - 40)[0]
    _add_referral_reward(PID_BASE + 11, amount=4, kind="commission", status="queued", txn_id="REF-T457-Q")
    rw_void = _add_referral_reward(PID_BASE + 12, amount=1, kind="welcome", status="queued", txn_id="REF-T457-V")
    conn = A.db()
    with conn:
        assert A.action_referral_reward(conn, rw_void, "void", NOW - 30)[0]
    conn.close()

    conn = A.db()
    st = A.owner_stats(conn, NOW)
    sm = A.summary(conn, NOW)
    uw_c = A.uw_claims(conn, NOW)["totals"]
    daily = A.daily_summary_data(conn, NOW)
    conn.close()

    assert st["claims_paid"] == b_stats["claims_paid"]
    assert st["xanax_paid_total"] == b_stats["xanax_paid_total"]
    assert st["usd_paid_priced"] == b_stats["usd_paid_priced"]
    assert sm["xanax_paid_out"] == b_sum["xanax_paid_out"]
    assert uw_c["paid_count"] == b_uw_c["paid_count"]
    assert uw_c["paid_xanax"] == b_uw_c["paid_xanax"]
    assert daily["claims_paid"] == b_daily["claims_paid"]
    assert daily["xanax_paid_out"] == b_daily["xanax_paid_out"]


def test_referral_reward_configured_price_and_idempotent_backfill_preserves_manual():
    # Insert one historical unpriced paid referral reward and one manually priced paid referral reward
    rw_unpriced = _add_referral_reward(PID_BASE + 20, amount=3, kind="commission", status="paid",
                                       txn_id="REF-T457-HIST", paid_at=NOW - 5000, price=None)
    rw_manual = _add_referral_reward(PID_BASE + 21, amount=2, kind="commission", status="paid",
                                     txn_id="REF-T457-MAN", paid_at=NOW - 4000, price=900000)

    # Configured price override applies to newly paid & backfilled unpriced rewards
    conn = A.db()
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('xanax_price_usd', '850000')")
    conn.close()

    A.init_db()
    A.init_db()  # idempotent

    conn = A.db()
    r1 = dict(conn.execute("SELECT * FROM referral_rewards WHERE id = ?", (rw_unpriced,)).fetchone())
    r2 = dict(conn.execute("SELECT * FROM referral_rewards WHERE id = ?", (rw_manual,)).fetchone())
    conn.close()

    assert r1["xanax_price_usd"] == 850000 and r1["usd_value"] == 3 * 850000 and r1["price_source"] == "backfill"
    assert r2["xanax_price_usd"] == 900000 and r2["usd_value"] == 2 * 900000 and r2["price_source"] == "manual"


def test_test_mode_payouts_excluded_from_all_trackers():
    conn = A.db()
    b_stats = A.owner_stats(conn, NOW)
    b_sum = A.summary(conn, NOW)
    b_uw_c = A.uw_claims(conn, NOW)["totals"]
    b_daily = A.daily_summary_data(conn, NOW)
    conn.close()

    p_test = _add_policy(PID_BASE + 30, ptype="fulljump", status="expired", test_mode=1)
    c_test = _add_claim(p_test, PID_BASE + 30, payout=7, status="pending")
    conn = A.db()
    with conn:
        assert A.action_pay_claim(conn, c_test, NOW - 20)[0]
    conn.close()
    p_test2 = _add_policy(PID_BASE + 31, ptype="fulljump", status="expired", test_mode=1)
    r_test = _add_hj_refund(p_test2, PID_BASE + 31, amount=2, status="eligible")
    assert A.resolve_hj_refund(r_test, "pay", now=NOW - 15)[0]

    conn = A.db()
    st = A.owner_stats(conn, NOW)
    sm = A.summary(conn, NOW)
    uw_c = A.uw_claims(conn, NOW)["totals"]
    daily = A.daily_summary_data(conn, NOW)
    conn.close()

    assert st["claims_paid"] == b_stats["claims_paid"]
    assert st["xanax_paid_total"] == b_stats["xanax_paid_total"]
    assert sm["xanax_paid_out"] == b_sum["xanax_paid_out"]
    assert uw_c["paid_count"] == b_uw_c["paid_count"]
    assert uw_c["paid_xanax"] == b_uw_c["paid_xanax"]
    assert daily["claims_paid"] == b_daily["claims_paid"]
