"""t436u/t437u/t438u: paid Happy Jump refunds counted as paid claims with Xanax $ cost in the
Owner stats ticker/tracker ONLY (backdated to the first real policy written); underwriting,
summary, and daily summary remain unchanged."""
import time

import pytest

from conftest import A

NOW = int(time.time())
PID = 9730001


def _clear():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM policy_refund_audit WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN 9730000 AND 9730999)")
        conn.execute("DELETE FROM policy_refunds WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN 9730000 AND 9730999)")
        conn.execute("DELETE FROM claims WHERE player_id BETWEEN 9730000 AND 9730999")
        conn.execute("DELETE FROM policies WHERE player_id BETWEEN 9730000 AND 9730999")
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _clear()
    yield
    _clear()


def _add_policy(pid=PID, ptype="fulljump", paid_at=None, end_time=None, test_mode=0, status="expired"):
    cfg = A.POLICIES[ptype]
    paid_at = (NOW - 7200) if paid_at is None else paid_at
    end_time = (NOW - 600) if end_time is None else end_time
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent,
               created_at, end_time, max_claims, claims_used, has_overdose_x, status, duration_hours,
               paid_at, multiplier, test_mode)
               VALUES (?, 'HJPlayer', ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, 1, ?)""",
            (pid, ptype, cfg["message"], cfg["base"], cfg["base"], paid_at - 60, end_time,
             cfg["max_claims"], status, cfg["hours"], paid_at, test_mode))
        rid = cur.lastrowid
    conn.close()
    return rid


def _add_refund(policy_id, pid=PID, amount=2, status="eligible", created_at=None, resolved_at=None,
                price=None, source=None):
    created_at = (NOW - 300) if created_at is None else created_at
    usd = amount * price if price is not None else None
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policy_refunds (policy_id, player_id, player_name, policy_type, amount_xanax,
               status, reason, created_at, resolved_at, resolved_by, xanax_price_usd, usd_value,
               price_source, price_recorded_at)
               VALUES (?, ?, 'HJPlayer', 'fulljump', ?, ?, 'Happy Jump coverage ended', ?, ?, ?, ?, ?, ?, ?)""",
            (policy_id, str(pid), amount, status, created_at, resolved_at,
             "owner" if status in ("paid", "voided") else None,
             price, usd, source, resolved_at if usd is not None else None))
        rid = cur.lastrowid
    conn.close()
    return rid


def _add_priced_claim(policy_id, pid=PID, payout=10, paid_at=None, price=840000):
    paid_at = (NOW - 1000) if paid_at is None else paid_at
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, paid_at,
               payout, xanax_price_usd, usd_value, price_source, price_recorded_at)
               VALUES (?, ?, 'OD', 'paid', ?, ?, ?, ?, ?, 'torn_api', ?)""",
            (policy_id, pid, paid_at - 60, paid_at, payout, price, payout * price, paid_at))
        cid = cur.lastrowid
    conn.close()
    return cid


def test_paid_refund_counted_in_tracker_only_not_underwriting_or_daily(monkeypatch):
    conn = A.db()
    base_stats = A.owner_stats(conn, NOW)
    base_sum = A.summary(conn, NOW)
    base_daily = A.daily_summary_data(conn, NOW)
    base_uw_c = A.uw_claims(conn, NOW)["totals"]
    base_uw_p = A.uw_profitability(conn, NOW)["totals"]
    conn.close()

    monkeypatch.setattr(A, "fetch_xanax_price", lambda *a, **k: 850000)
    pol = _add_policy()
    rid = _add_refund(pol, amount=2, status="eligible")
    ok, msg, row = A.resolve_hj_refund(rid, "pay", now=NOW - 10)
    assert ok, msg
    # t442u: paid refunds use the configured $820,000 price per Xanax (not the live market price)
    assert row["xanax_price_usd"] == 820000 and row["usd_value"] == 1640000 and row["price_source"] == "default"

    conn = A.db()
    st = A.owner_stats(conn, NOW)
    sm = A.summary(conn, NOW)
    ds = A.daily_summary_data(conn, NOW)
    uw_c = A.uw_claims(conn, NOW)["totals"]
    uw_p = A.uw_profitability(conn, NOW)["totals"]
    conn.close()

    # Included in Owner stats ticker/tracker
    assert st["claims_paid"] == base_stats["claims_paid"] + 1
    assert st["claims_total"] == base_stats["claims_total"] + 1
    assert st["xanax_paid_total"] == base_stats["xanax_paid_total"] + 2
    assert st["usd_paid_priced"] == base_stats["usd_paid_priced"] + 1640000
    assert st["paid_claims_priced"] == base_stats["paid_claims_priced"] + 1
    assert st["paid_claims_unpriced"] == base_stats["paid_claims_unpriced"]
    assert st["refunds_paid_count"] == base_stats["refunds_paid_count"] + 1
    assert st["refunds_paid_xanax"] == base_stats["refunds_paid_xanax"] + 2

    # t457u: all Xanax payouts are now counted as claim payments across summary, daily summary, and underwriting too
    assert sm["xanax_paid_out"] == base_sum["xanax_paid_out"] + 2
    assert ds["claims_paid"] == base_daily["claims_paid"] + 1
    assert ds["xanax_paid_out"] == base_daily["xanax_paid_out"] + 2
    assert uw_c["paid_count"] == base_uw_c["paid_count"] + 1
    assert uw_c["paid_xanax"] == base_uw_c["paid_xanax"] + 2
    assert uw_p["paid_claims"] == base_uw_p["paid_claims"] + 2


def test_paid_refund_priced_at_configured_default_when_market_price_unavailable(monkeypatch):
    conn = A.db()
    base = A.owner_stats(conn, NOW)
    conn.close()

    monkeypatch.setattr(A, "fetch_xanax_price", lambda *a, **k: None)
    pol = _add_policy()
    rid = _add_refund(pol, amount=2, status="eligible")
    ok, _, row = A.resolve_hj_refund(rid, "pay", now=NOW - 10)
    # t442u: when the market price is unavailable the configured $820,000 default is recorded instead of NULL
    assert ok and row["xanax_price_usd"] == 820000 and row["usd_value"] == 1640000 and row["price_source"] == "default"

    conn = A.db()
    st = A.owner_stats(conn, NOW)
    conn.close()
    assert st["claims_paid"] == base["claims_paid"] + 1
    assert st["xanax_paid_total"] == base["xanax_paid_total"] + 2
    assert st["usd_paid_priced"] == base["usd_paid_priced"] + 1640000
    assert st["paid_claims_priced"] == base["paid_claims_priced"] + 1
    assert st["paid_claims_unpriced"] == base["paid_claims_unpriced"]
    assert st["xanax_paid_unpriced"] == base["xanax_paid_unpriced"]


def test_backdated_to_first_real_policy_and_idempotent_backfill():
    # Very old real policy (1 year before cutoff) with a historical paid refund lacking price
    early_ts = NOW - 365 * 86400
    pol_claim = _add_policy(pid=PID, ptype="xanax1", paid_at=early_ts, end_time=early_ts + 7200)
    _add_priced_claim(pol_claim, pid=PID, payout=10, paid_at=early_ts + 100, price=810000)

    pol_old = _add_policy(pid=PID + 1, ptype="fulljump", paid_at=early_ts, end_time=early_ts + 3600)
    rid_old = _add_refund(pol_old, pid=PID + 1, amount=2, status="paid",
                          created_at=early_ts + 3600, resolved_at=early_ts + 4000, price=None)
    # A refund that already has an explicit torn_api price (must never be overwritten by backfill)
    pol_keep = _add_policy(pid=PID + 2, ptype="fulljump", paid_at=early_ts + 10, end_time=early_ts + 3610)
    rid_keep = _add_refund(pol_keep, pid=PID + 2, amount=2, status="paid",
                           created_at=early_ts + 3610, resolved_at=early_ts + 4010, price=920000, source="torn_api")

    A.init_db()
    conn = A.db()
    st1 = A.owner_stats(conn, NOW)
    r_old = conn.execute("SELECT * FROM policy_refunds WHERE id = ?", (rid_old,)).fetchone()
    r_keep = conn.execute("SELECT * FROM policy_refunds WHERE id = ?", (rid_keep,)).fetchone()
    conn.close()

    # t446u: unpriced paid refunds are backfilled at the configured $820,000 price per Xanax
    assert r_old["xanax_price_usd"] == 820000 and r_old["usd_value"] == 1640000 and r_old["price_source"] == "backfill"
    assert r_keep["xanax_price_usd"] == 920000 and r_keep["usd_value"] == 1840000 and r_keep["price_source"] == "torn_api"

    # Running init_db again is idempotent (no double-counting, no price overwrite)
    A.init_db()
    conn = A.db()
    st2 = A.owner_stats(conn, NOW)
    conn.close()
    assert st2["claims_paid"] == st1["claims_paid"]
    assert st2["xanax_paid_total"] == st1["xanax_paid_total"]
    assert st2["usd_paid_priced"] == st1["usd_paid_priced"]


def test_excludes_test_policies_and_unpaid_or_voided_refunds():
    conn = A.db()
    base = A.owner_stats(conn, NOW)
    conn.close()

    # 1. Test policy with paid refund -> excluded
    tpol = _add_policy(pid=PID, test_mode=1)
    _add_refund(tpol, pid=PID, amount=2, status="paid", resolved_at=NOW - 10, price=850000, source="torn_api")
    # 2. Real policy with eligible (unpaid) refund -> excluded
    epol = _add_policy(pid=PID + 1, test_mode=0)
    _add_refund(epol, pid=PID + 1, amount=2, status="eligible")
    # 3. Real policy with voided (dismissed) refund -> excluded
    vpol = _add_policy(pid=PID + 2, test_mode=0)
    _add_refund(vpol, pid=PID + 2, amount=2, status="voided", resolved_at=NOW - 10)

    conn = A.db()
    st = A.owner_stats(conn, NOW)
    conn.close()

    assert st["claims_paid"] == base["claims_paid"]
    assert st["claims_total"] == base["claims_total"]
    assert st["xanax_paid_total"] == base["xanax_paid_total"]
    assert st["usd_paid_priced"] == base["usd_paid_priced"]
