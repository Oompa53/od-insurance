"""t415u/t416u: At a glance 'Expected losses' (base OD chance without Overdose X perks) and 'Xanax inventory'."""
import os
import time

import pytest

from conftest import A, ROOT

NOW = int(time.time())
PX, PE = 0.025, 0.035
_pid = [9600000]


BASE = {}


def _clear():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM policies WHERE player_id >= 9600000")
    conn.close()


def delta():
    """Losses and policy count added by this test's rows (other test modules share the database)."""
    r = losses()
    return dict(r, expected_xanax=round(r["expected_xanax"] - BASE["expected_xanax"], 2),
                active_policies=r["active_policies"] - BASE["active_policies"])


@pytest.fixture(autouse=True)
def clean():
    _clear()
    BASE.clear()
    BASE.update(losses())
    yield
    _clear()


def add(ptype, status="active", test_mode=0, ends_in=None, claims_used=0, odx=0, mult=1, paid=True,
        refund=None, doses_used=None, dose_cap=None, paid_ago=0):
    _pid[0] += 1
    cfg = A.POLICIES[ptype]
    hours = cfg["hours"]
    ends_in = hours * 3600 - paid_ago if ends_in is None else ends_in
    prem = cfg.get("premiums", {}).get(mult, cfg["base"] * mult)
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, payout_version, multiplier,
               test_mode, refund_status, dose_cap, doses_used, tier_ladder)
               VALUES (?, 'PL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (_pid[0], ptype, cfg["message"], prem, prem, NOW - paid_ago - 60, NOW + ends_in, cfg["max_claims"], claims_used,
             odx, status, hours, (NOW - paid_ago) if paid else None, A.PAYOUT_VERSION_CURRENT.get(ptype), mult, test_mode,
             refund, cfg.get("dose_cap", 0) if dose_cap is None else dose_cap, doses_used, A.STACKCAT_LADDER_CURRENT))
        row = conn.execute("SELECT * FROM policies WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return row


def std(row, drug, tier=None):
    conn = A.db()
    try:
        return A.calc_payout(conn, row, drug, NOW, odx=False, tier=tier)[0]
    finally:
        conn.close()


def losses():
    conn = A.db()
    try:
        return A.potential_losses(conn, NOW)
    finally:
        conn.close()


def test_constants():
    assert A.BASE_OD_RISK_XANAX == 0.025 and A.BASE_OD_RISK_ECSTASY == 0.035


def test_no_active_policies_zero():
    r = delta()
    assert r["expected_xanax"] == 0 and r["active_policies"] == 0


def test_single_xanax_and_ecstasy_use_base_rates_even_with_odx():
    x = add("xanax1", odx=1)
    e = add("ecstasy")
    want = PX * std(x, "xanax") + PE * std(e, "ecstasy")
    r = delta()
    assert r["active_policies"] == 2
    assert r["expected_xanax"] == pytest.approx(round(want, 2), abs=0.011)


def test_odx_policy_valued_at_standard_payout():
    x = add("xanax1", odx=1)
    conn = A.db()
    std_amt = A.calc_payout(conn, x, "xanax", NOW, odx=False)[0]
    odx_amt = A.calc_payout(conn, x, "xanax", NOW, odx=True)[0]
    conn.close()
    assert odx_amt > std_amt
    assert delta()["expected_xanax"] == pytest.approx(round(PX * std_amt, 2), abs=0.011)


def test_stackcat_ladder():
    s = add("stackcat")
    lad = A.tier_ladder_for(s)
    want = sum(((1 - PX) ** (k - 1)) * PX * std(s, "xanax", tier=k) for k in range(1, 5))
    assert len(lad) == 4
    assert delta()["expected_xanax"] == pytest.approx(round(want, 2), abs=0.011)


def test_stackcat_skips_doses_already_taken():
    s = add("stackcat", doses_used=2)
    want = PX * std(s, "xanax", tier=3) + (1 - PX) * PX * std(s, "xanax", tier=4)
    assert delta()["expected_xanax"] == pytest.approx(round(want, 2), abs=0.011)


def test_fulljump():
    f = add("fulljump")
    no_x = (1 - PX) ** 4
    want = (1 - no_x) * std(f, "xanax") + no_x * PE * std(f, "ecstasy")
    assert delta()["expected_xanax"] == pytest.approx(round(want, 2), abs=0.011)


@pytest.mark.parametrize("ptype,doses,claims", [("weekprot", 21, 2), ("monthly", 85, 4), ("weekess", 21, 2)])
def test_multidose_full_period(ptype, doses, claims):
    w = add(ptype)
    want = min(claims, doses * PX) * std(w, "xanax")
    assert delta()["expected_xanax"] == pytest.approx(round(want, 2), abs=0.011)


def test_multidose_scales_with_remaining_time():
    half = 168 * 3600 // 2
    w = add("weekprot", paid_ago=half, ends_in=half)
    want = min(2, 21 * 0.5 * PX) * std(w, "xanax")
    assert delta()["expected_xanax"] == pytest.approx(round(want, 2), abs=0.02)


def test_multidose_uses_tracked_doses_left():
    w = add("monthly", doses_used=80)   # 5 doses left, 4 claims
    want = min(4, 5 * PX) * std(w, "xanax")
    assert delta()["expected_xanax"] == pytest.approx(round(want, 2), abs=0.011)


def test_one_claim_left_uses_at_least_one_od_probability():
    w = add("weekprot", claims_used=1)
    want = (1 - (1 - PX) ** 21) * std(w, "xanax")
    assert delta()["expected_xanax"] == pytest.approx(round(want, 2), abs=0.011)


def test_excluded_policies():
    add("xanax1", test_mode=1)
    add("xanax1", status="expired", ends_in=-10)
    add("xanax1", ends_in=-10)                      # active status but coverage ended
    add("xanax1", status="pending", paid=False)
    add("xanax1", status="replaced")
    add("xanax1", refund="refunded")
    add("weekprot", claims_used=2)                  # exhausted
    r = delta()
    assert r["expected_xanax"] == 0 and r["active_policies"] == 0
    add("xanax1")
    assert delta()["active_policies"] == 1


def test_inventory_from_reserve_status():
    conn = A.db()
    rs = A.reserve_status(conn, NOW)
    conn.close()
    r = losses()
    assert r["inventory_xanax"] == rs["xanax"]
    assert r["inventory_source"] == rs["source"]
    assert r["inventory_source_label"] == rs["source_label"]


def test_unreadable_payout_version_does_not_break_dashboard():
    w = add("weekprot")
    conn = A.db()
    with conn:
        conn.execute("UPDATE policies SET payout_version = 'old-rates' WHERE id = ?", (w["id"],))
    conn.close()
    assert delta()["active_policies"] == 1


def test_dashboard_summary_includes_potential_losses(client, owner_headers):
    add("xanax1")
    resp = client.get("/api/admin/dashboard", headers=owner_headers)
    assert resp.status_code == 200
    pl = resp.get_json()["summary"]["potential_losses"]
    for k in ("expected_xanax", "active_policies", "rates", "inventory_xanax", "inventory_source", "inventory_source_label"):
        assert k in pl
    assert pl["rates"] == {"xanax": 0.025, "ecstasy": 0.035}


def test_frontend_wiring_and_csp():
    js = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    assert 'tile("Expected losses"' in js and 'tile("Xanax inventory"' in js
    assert "s.potential_losses" in js and "no-ODX risk" in js
    assert js.index('tile("Unmatched payments"') < js.index('tile("Expected losses"') < js.index('tile("Xanax inventory"')
    assert 'id="dash-summary"' in html
    assert "onclick=" not in js and 'style="' not in html
