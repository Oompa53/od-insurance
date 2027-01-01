"""OIB-154: owner-only manual policy entry on the Owner Dashboard, any active type, multiplier 1x-10x."""
import datetime
import os
import time

import pytest

from conftest import A, OWNER_KEY, player_key
from helpers import od_event

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LO, HI = 9740000, 9740999
NOW = int(time.time())


def _clear():
    conn = A.db()
    with conn:
        sub = "SELECT id FROM policies WHERE player_id BETWEEN ? AND ?"
        conn.execute(f"DELETE FROM policy_snapshots WHERE policy_id IN ({sub})", (LO, HI))
        conn.execute("DELETE FROM claims WHERE player_id BETWEEN ? AND ?", (LO, HI))
        conn.execute("DELETE FROM od_trackers WHERE player_id BETWEEN ? AND ?", (LO, HI))
        conn.execute(f"DELETE FROM policy_refund_audit WHERE policy_id IN ({sub})", (LO, HI))
        conn.execute(f"DELETE FROM policy_refunds WHERE policy_id IN ({sub})", (LO, HI))
        conn.execute("DELETE FROM unmatched_payments WHERE sender_id BETWEEN ? AND ?", (LO, HI))
        conn.execute("DELETE FROM policies WHERE player_id BETWEEN ? AND ?", (LO, HI))
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _clear()
    yield
    _clear()


def enter(client, headers, **body):
    return client.post("/api/admin/manual-policy", json=body, headers=headers)


def row(policy_id):
    conn = A.db()
    r = dict(conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone())
    conn.close()
    return r


def src(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- auth
def test_unauthenticated_rejected(client):
    assert client.post("/api/admin/manual-policy", json={"player_id": LO + 1, "policy_type": "xanax1", "multiplier": 5}).status_code == 401
    assert client.get("/api/admin/manual-policy").status_code == 401


def test_player_key_rejected(client):
    r = client.post("/api/admin/manual-policy", json={"api_key": player_key(LO + 2), "player_id": LO + 2,
                                                      "policy_type": "xanax1", "multiplier": 5})
    assert r.status_code == 403
    conn = A.db()
    assert conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = ?", (LO + 2,)).fetchone()[0] == 0
    conn.close()


def test_owner_key_in_body_allowed(client):
    r = client.post("/api/admin/manual-policy", json={"api_key": OWNER_KEY, "player_id": LO + 3, "policy_type": "xanax1",
                                                      "multiplier": 2})
    assert r.status_code == 200, r.get_json()


def test_catalog_owner_only(client, owner_headers):
    d = client.get("/api/admin/manual-policy", headers=owner_headers).get_json()
    assert d["max_multiplier"] == 10
    assert [t["policy_type"] for t in d["types"]] == list(A.SELLABLE_TYPES)
    assert set(A.SELLABLE_TYPES) == {"ecstasy", "xanax1", "stackcat", "fulljump", "weekprot", "weekess", "monthly"}


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize("mult", [0, 11, -1, 2.5, "2.5", "abc", True, None, "1e1"])
def test_bad_multiplier_rejected(client, owner_headers, mult):
    r = enter(client, owner_headers, player_id=LO + 10, policy_type="weekprot", multiplier=mult)
    assert r.status_code == 400, r.get_json()
    assert "Multiplier" in r.get_json()["error"]


@pytest.mark.parametrize("ptype", ["vicodin", "lsd", "stack48", "weekly", "week1", "week2", "week3"])
def test_retired_types_rejected(client, owner_headers, ptype):
    r = enter(client, owner_headers, player_id=LO + 11, policy_type=ptype, multiplier=2)
    assert r.status_code == 400 and "retired" in r.get_json()["error"]


@pytest.mark.parametrize("ptype", ["", "nope", "OD WEEK"])
def test_unknown_type_rejected(client, owner_headers, ptype):
    assert enter(client, owner_headers, player_id=LO + 12, policy_type=ptype, multiplier=2).status_code == 400


@pytest.mark.parametrize("pid", ["", "abc", "0", "-5", "12.5", None])
def test_bad_player_id_rejected(client, owner_headers, pid):
    assert enter(client, owner_headers, player_id=pid, policy_type="weekprot", multiplier=2).status_code == 400


@pytest.mark.parametrize("prem", [-1, 1.5, "x", True])
def test_bad_premium_rejected(client, owner_headers, prem):
    assert enter(client, owner_headers, player_id=LO + 13, policy_type="weekprot", multiplier=2, premium=prem).status_code == 400


def test_future_start_rejected(client, owner_headers):
    r = enter(client, owner_headers, player_id=LO + 14, policy_type="weekprot", multiplier=2, start=NOW + 3600)
    assert r.status_code == 400 and "future" in r.get_json()["error"]
    assert enter(client, owner_headers, player_id=LO + 14, policy_type="weekprot", multiplier=2, start="not a date").status_code == 400


# ---------------------------------------------------------------- pricing
EXPECTED = {
    "xanax1": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    "ecstasy": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    "stackcat": [4, 7, 12, 16, 20, 24, 28, 32, 36, 40],
    "fulljump": [2, 4, 6, 8, 10, 12, 14, 16, 18, 20],
    "weekprot": [20, 40, 60, 80, 100, 120, 140, 160, 180, 200],
    "weekess": [11, 22, 33, 44, 55, 66, 77, 88, 99, 110],
    "monthly": [40, 80, 120, 160, 200, 240, 280, 320, 360, 400],
}


@pytest.mark.parametrize("ptype", sorted(EXPECTED))
def test_default_premium_table(client, owner_headers, ptype):
    for m in range(1, 11):
        pid = LO + 100 + m
        r = enter(client, owner_headers, player_id=pid, policy_type=ptype, multiplier=m)
        assert r.status_code == 200, (ptype, m, r.get_json())
        p = row(r.get_json()["policy_id"])
        assert p["premium"] == EXPECTED[ptype][m - 1], (ptype, m)
        assert p["multiplier"] == m and p["owner_manual"] == 1
    public = [pr for _, pr in A.premium_options(A.POLICIES[ptype])]
    assert public == EXPECTED[ptype][:len(A.POLICIES[ptype]["mults"])]


def test_public_multipliers_unchanged():
    assert {t: A.POLICIES[t]["mults"] for t in A.SELLABLE_TYPES} == {
        "ecstasy": [1, 2, 3], "xanax1": [1, 2, 3], "stackcat": [1, 2, 3], "fulljump": [1, 2, 3, 4],
        "weekprot": [1, 2, 3], "weekess": [1, 2, 3], "monthly": [1, 2, 3]}
    assert A.POLICIES["stackcat"]["premiums"] == {1: 4, 2: 7, 3: 12}


def test_premium_override_and_comp(client, owner_headers):
    r = enter(client, owner_headers, player_id=LO + 20, policy_type="stackcat", multiplier=6, premium=0, note="comp for event")
    assert r.status_code == 200, r.get_json()
    p = row(r.get_json()["policy_id"])
    assert p["premium"] == 0 and p["multiplier"] == 6 and p["manual_note"] == "comp for event"
    r = enter(client, owner_headers, player_id=LO + 21, policy_type="monthly", multiplier=5, premium="150")
    p = row(r.get_json()["policy_id"])
    assert p["premium"] == 150 and p["multiplier"] == 5   # override does not change the stored multiplier


def test_terms_copied_from_type(client, owner_headers):
    r = enter(client, owner_headers, player_id=LO + 22, policy_type="fulljump", multiplier=7, player_name="Manual HJ")
    p = row(r.get_json()["policy_id"])
    assert p["dose_cap"] == 4 and p["ecstasy_dose_cap"] == 1 and p["max_claims"] == 1 and p["duration_hours"] == 72
    assert p["player_name"] == "Manual HJ" and p["payout_version"] == A.PAYOUT_VERSION_CURRENT["fulljump"]
    assert p["status"] == "active" and p["paid_at"] == p["created_at"] and p["end_time"] == p["paid_at"] + 72 * 3600
    assert p["has_overdose_x"] == 0 and p["odx_source"] == "none" and p["test_mode"] == 0
    r = enter(client, owner_headers, player_id=LO + 23, policy_type="stackcat", multiplier=10)
    p = row(r.get_json()["policy_id"])
    assert p["dose_cap"] == 4 and p["tier_ladder"] == A.STACKCAT_LADDER_CURRENT
    r = enter(client, owner_headers, player_id=LO + 24, policy_type="monthly", multiplier=4)
    assert row(r.get_json()["policy_id"])["dose_cap"] == 85


def test_owner_set_overdose_x(client, owner_headers):
    r = enter(client, owner_headers, player_id=LO + 25, policy_type="weekess", multiplier=4, overdose_x=True)
    p = row(r.get_json()["policy_id"])
    assert p["has_overdose_x"] == 1 and p["odx_source"] == "owner"
    conn = A.db()
    assert A.calc_payout(conn, p, "xanax", NOW)[0] == 20 * 4
    conn.close()


# ---------------------------------------------------------------- start time
def test_past_start_sets_coverage_from_start(client, owner_headers):
    start = NOW - 2 * 86400
    txt = datetime.datetime.fromtimestamp(start, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")
    start_min = start - start % 60
    r = enter(client, owner_headers, player_id=LO + 30, policy_type="monthly", multiplier=4, start=txt)
    assert r.status_code == 200, r.get_json()
    p = row(r.get_json()["policy_id"])
    assert p["paid_at"] == start_min and p["end_time"] == start_min + 720 * 3600
    assert p["created_at"] >= NOW and p["manual_entered_at"] == p["created_at"]
    # coverage already over -> stored expired
    r = enter(client, owner_headers, player_id=LO + 31, policy_type="xanax1", multiplier=4, start=NOW - 5 * 3600)
    p = row(r.get_json()["policy_id"])
    assert p["status"] == "expired" and p["end_time"] == p["paid_at"] + 2 * 3600


def test_overlap_and_rules(client, owner_headers):
    assert enter(client, owner_headers, player_id=LO + 40, policy_type="weekprot", multiplier=4).status_code == 200
    r = enter(client, owner_headers, player_id=LO + 40, policy_type="weekprot", multiplier=5)
    assert r.status_code == 409 and "already has" in r.get_json()["error"]
    # Happy Jump cannot be combined with another active Xanax policy
    r = enter(client, owner_headers, player_id=LO + 40, policy_type="fulljump", multiplier=5)
    assert r.status_code == 409
    # a shorter Xanax policy cannot replace a longer active one
    r = enter(client, owner_headers, player_id=LO + 40, policy_type="xanax1", multiplier=5)
    assert r.status_code == 409
    # existing policy untouched (not replaced)
    conn = A.db()
    rows = conn.execute("SELECT status FROM policies WHERE player_id = ?", (LO + 40,)).fetchall()
    conn.close()
    assert [x["status"] for x in rows] == ["active"]


# ---------------------------------------------------------------- claims and payouts
@pytest.mark.parametrize("ptype,mult,expected", [
    ("xanax1", 5, 36 * 5), ("ecstasy", 10, 22 * 10), ("weekprot", 4, 31 * 4), ("weekess", 7, 16 * 7),
    ("monthly", 10, 16 * 10), ("fulljump", 6, 7 * 6), ("stackcat", 4, 55 * 4), ("stackcat", 10, 55 * 10),
])
def test_payout_at_manual_multiplier(client, owner_headers, ptype, mult, expected):
    pid = LO + 200 + mult
    r = enter(client, owner_headers, player_id=pid, policy_type=ptype, multiplier=mult)
    assert r.status_code == 200, r.get_json()
    p = row(r.get_json()["policy_id"])
    drug = "ecstasy" if ptype == "ecstasy" else "xanax"
    conn = A.db()
    total, bd = A.calc_payout(conn, p, drug, int(time.time()), tier=4 if ptype == "stackcat" else None)
    conn.close()
    assert bd["multiplier"] == mult
    assert bd["base_total"] == expected
    assert total == expected + bd["loyalty_bonus"]


def test_keyless_manual_claim_matches_manual_policy(client, owner_headers):
    pid = LO + 50
    r = enter(client, owner_headers, player_id=pid, policy_type="weekprot", multiplier=8)
    pol = r.get_json()["policy_id"]
    t = int(time.time()) - 30   # after the policy start (start = entry time)
    resp = client.post("/api/claim/manual", json={"player_id": pid, "event_text": od_event(t)})
    assert resp.status_code in (200, 201), resp.get_json()
    conn = A.db()
    claims = [dict(c) for c in conn.execute("SELECT * FROM claims WHERE player_id = ?", (pid,))]
    conn.close()
    assert len(claims) == 1 and claims[0]["policy_id"] == pol
    assert claims[0]["payout"] == 31 * 8 + (claims[0]["loyalty_bonus"] or 0)


def test_claim_before_past_start_not_covered(client, owner_headers):
    pid = LO + 51
    start = NOW - 3600
    r = enter(client, owner_headers, player_id=pid, policy_type="monthly", multiplier=5, start=start)
    p = row(r.get_json()["policy_id"])
    assert A.in_coverage(p, start - 1800) is False
    assert A.in_coverage(p, start + 600) is True


def test_dose_caps_not_scaled(client, owner_headers):
    r = enter(client, owner_headers, player_id=LO + 60, policy_type="weekess", multiplier=10)
    p = row(r.get_json()["policy_id"])
    assert p["dose_cap"] == 21
    conn = A.db()
    snap = conn.execute("SELECT source FROM policy_snapshots WHERE policy_id = ?", (p["id"],)).fetchone()
    conn.close()
    assert snap is not None and snap["source"] == "activation"


# ---------------------------------------------------------------- P&L, reports, dashboard, underwriting
def _pnl_daily(pnl):
    h = pnl["history"]
    if isinstance(h, dict):
        h = h["daily"]
    return {x["start_date"]: x for x in h}


def test_pnl_counts_manual_premium_on_start_date(client, owner_headers):
    conn = A.db()
    before = _pnl_daily(A.compute_owner_pnl(conn, int(time.time())))
    conn.close()
    start = NOW - 3 * 86400
    r = enter(client, owner_headers, player_id=LO + 70, policy_type="monthly", multiplier=5, start=start)
    assert r.status_code == 200, r.get_json()
    r0 = enter(client, owner_headers, player_id=LO + 71, policy_type="monthly", multiplier=5, premium=0)
    assert r0.status_code == 200
    conn = A.db()
    after = _pnl_daily(A.compute_owner_pnl(conn, int(time.time())))
    conn.close()
    day = datetime.datetime.fromtimestamp(start, datetime.timezone.utc).date().isoformat()
    today = datetime.datetime.fromtimestamp(NOW, datetime.timezone.utc).date().isoformat()
    assert after[day]["premiums_xanax"] - before.get(day, {}).get("premiums_xanax", 0) == 200
    if day != today:
        assert after[today]["premiums_xanax"] - before.get(today, {}).get("premiums_xanax", 0) == 0
    assert row(r0.get_json()["policy_id"])["premium"] == 0


def test_owner_policies_list_marks_manual(client, owner_headers):
    r = enter(client, owner_headers, player_id=LO + 80, policy_type="stackcat", multiplier=9, note="owner note")
    pol = r.get_json()["policy_id"]
    d = client.get(f"/api/admin/policies?player={LO + 80}", headers=owner_headers).get_json()
    items = d.get("items", d if isinstance(d, list) else [])
    hit = [x for x in items if x["id"] == pol]
    if not hit:
        d = client.get("/api/admin/policies?limit=500", headers=owner_headers).get_json()
        items = d.get("items", d if isinstance(d, list) else [])
        hit = [x for x in items if x["id"] == pol]
    assert hit and hit[0]["owner_manual"] is True and hit[0]["multiplier"] == 9 and hit[0]["manual_note"] == "owner note"
    csv = client.get("/api/admin/export/policies.csv", headers=owner_headers)
    assert csv.status_code == 200
    head = csv.get_data(as_text=True).splitlines()[0]
    assert "multiplier" in head and "owner_manual" in head and "manual_note" in head


def test_underwriting_uses_manual_multiplier(client, owner_headers):
    r = enter(client, owner_headers, player_id=LO + 81, policy_type="weekprot", multiplier=10)
    pol = r.get_json()["policy_id"]
    d = client.get("/api/admin/liability", headers=owner_headers).get_json()
    found = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("policy_id") == pol:
                found.append(x)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(d)
    assert found and found[0]["multiplier"] == 10 and found[0]["max_claim_payout"] == 31 * 10   # Standard 31 x 10x


# ---------------------------------------------------------------- Happy Jump refund
def test_manual_happy_jump_not_queued_for_free_refund(client, owner_headers):
    pid = LO + 90
    r = enter(client, owner_headers, player_id=pid, policy_type="fulljump", multiplier=5, start=NOW - 4 * 86400)
    assert r.status_code == 200, r.get_json()
    pol = r.get_json()["policy_id"]
    conn = A.db()
    saved = {k: A.get_setting(conn, k) for k in ("happy_jump_refund_enabled", "happy_jump_refund_cutoff_ts")}
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('happy_jump_refund_cutoff_ts', ?)", (str(NOW - 30 * 86400),))
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('happy_jump_refund_enabled', 'on')")
    conn.close()
    try:
        A.sweep_happy_jump_refunds(int(time.time()))
        conn = A.db()
        n = conn.execute("SELECT COUNT(*) FROM policy_refunds WHERE policy_id = ?", (pol,)).fetchone()[0]
        conn.close()
    finally:
        conn = A.db()
        with conn:
            for k, v in saved.items():
                if v is not None:
                    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
        conn.close()
    assert n == 0


# ---------------------------------------------------------------- no customer-side exposure
def test_customer_pages_do_not_offer_manual_entry():
    html = src("index.html")
    dash = html.index('id="owner-dashboard"')
    assert html.index('id="od-manual-policy"') > dash
    assert "Enter a policy manually" in html
    assert "/api/admin/manual-policy" not in html


def test_public_payment_amounts_above_public_prices_do_not_create_high_multipliers():
    for ptype, qty in (("stackcat", 16), ("stackcat", 40), ("xanax1", 5), ("xanax1", 10), ("fulljump", 10),
                       ("weekprot", 200), ("monthly", 400), ("ecstasy", 10), ("weekess", 110)):
        prices = [pr for _, pr in A.premium_options(A.POLICIES[ptype])]
        assert qty not in prices
    conn = A.db()
    try:
        with conn:
            ok = A.payment_auto_create(conn, "manual-test-evt-1", {"sender_id": LO + 95, "sender_name": "X", "qty": 40,
                                                                   "message": "OD STACKCAT"}, "stackcat", int(time.time()),
                                       "test", int(time.time()), [])
        assert ok is False
        assert conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = ?", (LO + 95,)).fetchone()[0] == 0
    finally:
        conn.close()


def test_customer_history_does_not_expose_manual_note(client, owner_headers):
    pid = LO + 96
    r = enter(client, owner_headers, player_id=pid, policy_type="weekess", multiplier=6, note="private owner note")
    assert r.status_code == 200
    h = client.post("/api/history", json={"api_key": player_key(pid)})
    assert h.status_code == 200
    assert "private owner note" not in h.get_data(as_text=True)
    assert "owner_manual" not in h.get_data(as_text=True)
    c = client.get(f"/api/coverage/{pid}")
    assert "private owner note" not in c.get_data(as_text=True) and "owner_manual" not in c.get_data(as_text=True)

def test_customer_views_do_not_show_manual_multiplier_above_public_max(client, owner_headers):
    pid = LO + 97
    r = enter(client, owner_headers, player_id=pid, policy_type="weekess", multiplier=6)
    assert r.status_code == 200
    h = client.post("/api/history", json={"api_key": player_key(pid)}).get_json()
    assert h and h[0]["multiplier"] is None
    c = client.get(f"/api/coverage/{pid}").get_json()
    assert c["active"] and c["active"][0]["multiplier"] is None
    # a manual policy within the public range still shows its multiplier
    pid2 = LO + 98
    assert enter(client, owner_headers, player_id=pid2, policy_type="weekess", multiplier=2).status_code == 200
    h2 = client.post("/api/history", json={"api_key": player_key(pid2)}).get_json()
    assert h2 and h2[0]["multiplier"] == 2
