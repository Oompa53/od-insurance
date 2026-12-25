"""OIB-146: customer bonuses (loyalty Silver +1 / Gold +2, Overdose X) in claim payouts on every claim path.

Customer Bonuses: loyalty depends on the Xanax premium of completed, claim-free policies whose coverage ended in the
last 90 days (Silver 25-49 -> +1, Gold 50+ -> +2 per claim), and does not apply to Single Xanax (xanax1) or Single
Ecstasy (new ecstasy rows). Overdose X pays the higher ODX amount; loyalty is added on top.
Loyalty is judged at claim time (when the claim is filed) on every path."""
import json
import os
import shutil
import sqlite3
import tempfile
import time

import pytest

from conftest import A, OWNER_KEY, player_key
from helpers import od_event, tct

NOW = int(time.time())
_seq = [8830000]
_toff = [0]


LO, HI = 8830001, 8830000 + 100000


def _clear_mine():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM policy_snapshots WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN ? AND ?)",
                     (LO, HI))
        for t in ("claims", "overdoses", "forwarded_events", "policies"):
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(%s)" % t)}
            col = "player_id" if "player_id" in cols else "sender_id"
            conn.execute("DELETE FROM %s WHERE %s BETWEEN ? AND ?" % (t, col), (LO, HI))
    conn.close()


_clear_mine()


@pytest.fixture(scope="module", autouse=True)
def _cleanup_after_module():
    """Leave the shared test database as it was, so later modules' dashboard lists are not crowded out."""
    yield
    _clear_mine()


def q(sql, args=()):
    conn = A.db()
    rows = [dict(r) for r in conn.execute(sql, args)]
    conn.close()
    return rows


def add_policy(player, ptype, mult=1, paid_ago=7200, ends_in=86400 * 3, status="active", odx=0, premium=None, **extra):
    cfg = A.POLICIES[ptype]
    if premium is None:
        premium = dict(A.premium_options(cfg)).get(mult, cfg["base"] * mult)
    cols = dict(player_id=player, player_name="P%d" % player, policy_type=ptype, message=cfg["message"], premium=premium,
                xanax_sent=premium, created_at=NOW - paid_ago - 60, end_time=NOW + ends_in, max_claims=cfg["max_claims"],
                claims_used=0, has_overdose_x=odx, status=status, duration_hours=cfg["hours"], paid_at=NOW - paid_ago,
                payout_version=A.PAYOUT_VERSION_CURRENT.get(ptype), multiplier=mult,
                loyalty_disabled=1 if ptype == "ecstasy" else 0)
    cols.update(extra)
    conn = A.db()
    with conn:
        cur = conn.execute("INSERT INTO policies (%s) VALUES (%s)" % (",".join(cols), ",".join("?" * len(cols))),
                           list(cols.values()))
    conn.close()
    return cur.lastrowid


def new_player(qualifying=0):
    """New player; qualifying > 0 adds a completed, claim-free Monthly policy (that premium) ended 10 days ago."""
    _seq[0] += 1
    p = _seq[0]
    if qualifying:
        add_policy(p, "monthly", premium=qualifying, paid_ago=86400 * 40, ends_in=-86400 * 10, status="expired")
    return p


def next_t():
    _toff[0] += 13
    return NOW - 1800 - _toff[0]


def ecs_event(t):
    return "%s You took some Ecstasy. You overdosed." % tct(t)


def ev(drug, t):
    return od_event(t) if drug == "xanax" else ecs_event(t)


def fwd_text(p, od_t, fwd_t, drug):
    return '%s <a href="https://www.torn.com/profiles.php?XID=%d">P%d</a> sent you an event: %s' % (tct(fwd_t), p, p,
                                                                                                ev(drug, od_t))


def claims_on(pol):
    return q("SELECT * FROM claims WHERE policy_id = ? ORDER BY id", (pol,))


def bd_of(c):
    return json.loads(c["payout_json"] or "{}")


# Expected payouts (1x, current payout versions): (standard, odx)
BASE = {("weekprot", "xanax"): (31, 37), ("weekess", "xanax"): (16, 20), ("monthly", "xanax"): (16, 19),
        ("fulljump", "xanax"): (7, 9), ("fulljump", "ecstasy"): (22, 26), ("xanax1", "xanax"): (36, 42),
        ("ecstasy", "ecstasy"): (22, 26)}
LOYALTY_EXCLUDED = {"xanax1", "ecstasy"}
BONUS = {0: 0, 25: 1, 50: 2}
TIER_NAME = {0: "Base", 25: "Silver", 50: "Gold"}


def expected(ptype, drug, qualifying, odx=False, mult=1):
    std, ox = BASE[(ptype, drug)]
    bonus = 0 if ptype in LOYALTY_EXCLUDED else BONUS[qualifying]
    return (ox if odx else std) * mult + bonus, bonus


def file_via(path, client, headers, p, pol, drug, t):
    if path == "keyed":
        r = client.post("/api/claim/manual", json={"api_key": player_key(p), "policy_id": pol, "event_text": ev(drug, t)})
        assert r.status_code == 200, r.get_json()
    elif path == "keyless":
        r = client.post("/api/claim/manual", json={"player_id": p, "policy_id": pol, "event_text": ev(drug, t)})
        assert r.status_code == 200, r.get_json()
    elif path == "keyless_no_policy":
        r = client.post("/api/claim/manual", json={"player_id": p, "event_text": ev(drug, t)})
        assert r.status_code == 200, r.get_json()
    elif path == "anon":
        conn = A.db()
        with conn:
            conn.execute("DELETE FROM overdoses")   # earlier detections must not become extra candidates
            conn.execute("""INSERT OR IGNORE INTO overdoses (player_id, od_count, window_start, window_end, drug, outcome,
                                   policy_id, detected_at) VALUES (?, 1, ?, ?, ?, 'not_covered', ?, ?)""",
                         (p, t - 3, t + 3, drug, pol, t + 3))
        conn.close()
        r = client.post("/api/claim/manual", json={"event_text": ev(drug, t)})
        assert r.status_code == 200 and r.get_json().get("claim_id"), r.get_json()
    elif path == "auto":
        conn = A.db()
        with conn:
            A.classify_overdose(conn, p, 1, drug, None, t - 10, t, NOW)
        conn.close()
    elif path == "forward_auto":
        conn = A.db()
        with conn:
            A.process_forwarded_events(conn, {"oib146-%d-%d" % (p, t): {"timestamp": NOW, "event": fwd_text(p, t, NOW, drug)}},
                                       NOW)
        conn.close()
    elif path == "forward_owner":
        conn = A.db()
        with conn:
            cur = conn.execute("""INSERT INTO forwarded_events (event_id, sender_id, sender_name, event_time, od_time, drug,
                                       raw_text, outcome, reason, policy_id, created_at)
                                   VALUES (?, ?, ?, ?, ?, ?, ?, 'needs_review', 'x', ?, ?)""",
                               ("oib146-m-%d-%d" % (p, t), p, "P%d" % p, NOW, t, drug, fwd_text(p, t, NOW, drug), pol, NOW))
        conn.close()
        r = client.post("/api/admin/forwards/%d/file_claim" % cur.lastrowid, json={"policy_id": pol}, headers=headers)
        assert r.status_code == 200, r.get_json()
    else:
        raise AssertionError(path)
    cs = claims_on(pol)
    assert len(cs) == 1, (path, cs)
    return cs[0]


PATHS = ["auto", "keyed", "keyless", "keyless_no_policy", "anon", "forward_auto", "forward_owner"]
TYPES = [("weekprot", "xanax"), ("weekess", "xanax"), ("monthly", "xanax"), ("fulljump", "xanax"),
         ("fulljump", "ecstasy"), ("xanax1", "xanax"), ("ecstasy", "ecstasy")]


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("ptype,drug", TYPES)
@pytest.mark.parametrize("qualifying", [0, 25, 50])
def test_every_path_and_policy_type_includes_loyalty(client, owner_headers, path, ptype, drug, qualifying):
    p = new_player(qualifying)
    pol = add_policy(p, ptype)
    c = file_via(path, client, owner_headers, p, pol, drug, next_t())
    exp, bonus = expected(ptype, drug, qualifying)
    bd = bd_of(c)
    assert c["drug"] == drug
    assert c["payout"] == exp, (path, ptype, drug, qualifying, c["payout"], exp)
    assert bd["loyalty_bonus"] == bonus
    assert bd["loyalty_tier"] == TIER_NAME[qualifying]
    assert c["loyalty_bonus"] == bonus and c["base_payout"] == exp - bonus
    assert bd["formula"].endswith("+ %d loyalty = %d" % (bonus, exp))


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("qualifying", [25, 50])
def test_legacy_ecstasy_rows_keep_loyalty(client, owner_headers, path, qualifying):
    p = new_player(qualifying)
    pol = add_policy(p, "ecstasy", loyalty_disabled=0)
    c = file_via(path, client, owner_headers, p, pol, "ecstasy", next_t())
    assert c["payout"] == 22 + BONUS[qualifying] and bd_of(c)["loyalty_bonus"] == BONUS[qualifying]


@pytest.mark.parametrize("path", ["auto", "keyed", "forward_auto", "forward_owner"])
@pytest.mark.parametrize("ptype,drug", [("weekprot", "xanax"), ("fulljump", "ecstasy"), ("monthly", "xanax")])
@pytest.mark.parametrize("qualifying", [0, 25, 50])
def test_overdose_x_and_multiplier_plus_loyalty(client, owner_headers, path, ptype, drug, qualifying):
    p = new_player(qualifying)
    pol = add_policy(p, ptype, mult=2, odx=1)
    c = file_via(path, client, owner_headers, p, pol, drug, next_t())
    exp, bonus = expected(ptype, drug, qualifying, odx=True, mult=2)
    bd = bd_of(c)
    assert c["payout"] == exp and bd["loyalty_bonus"] == bonus and bd["has_overdose_x"] is True
    assert "(Overdose X)" in bd["formula"]


@pytest.mark.parametrize("path", ["auto", "keyed", "keyless", "forward_auto", "forward_owner"])
@pytest.mark.parametrize("qualifying", [0, 25, 50])
@pytest.mark.parametrize("mult", [1, 2, 3])
def test_stackcat_ladder_gets_loyalty_on_approval(client, owner_headers, path, qualifying, mult):
    p = new_player(qualifying)
    pol = add_policy(p, "stackcat", mult=mult)
    c = file_via(path, client, owner_headers, p, pol, "xanax", next_t())
    r = client.post("/api/admin/claims/%d/approve" % c["id"], json={"tier": 2}, headers=owner_headers)
    assert r.status_code == 200, r.get_json()
    c = claims_on(pol)[0]
    bd = bd_of(c)
    ladder = A.tier_ladder_for(q("SELECT * FROM policies WHERE id = ?", (pol,))[0])
    exp = ladder[1][0] * mult + BONUS[qualifying]
    assert c["status"] == "pending" and c["payout"] == exp
    assert bd["loyalty_bonus"] == BONUS[qualifying]
    assert "+ %d loyalty = %d" % (BONUS[qualifying], exp) in bd["formula"]
    if mult != 1:
        assert " x %d " % mult in bd["formula"]


def approve_if_needed(client, headers, c, **body):
    if c["status"] == "needs_review":
        r = client.post("/api/admin/claims/%d/approve" % c["id"], json=body, headers=headers)
        assert r.status_code == 200, r.get_json()


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("qualifying", [25, 50])
def test_paid_amount_usd_and_dashboard_send_include_bonus(client, owner_headers, path, qualifying):
    p = new_player(qualifying)
    pol = add_policy(p, "fulljump", odx=1)
    c = file_via(path, client, owner_headers, p, pol, "ecstasy", next_t())
    approve_if_needed(client, owner_headers, c)
    c = claims_on(pol)[0]
    exp = 26 + BONUS[qualifying]
    assert c["status"] == "pending" and c["payout"] == exp
    dash = client.get("/api/admin/dashboard", headers=owner_headers).get_json()
    row = [x for x in dash["claims"] if x["id"] == c["id"]][0]
    assert row["payout"] == exp and row["send_amount"] == exp
    assert row["send_line"] == "Send %d Xanax to P%d [%d]" % (exp, p, p)
    assert row["payout_breakdown"]["loyalty_bonus"] == BONUS[qualifying]
    assert "+ %d loyalty = %d" % (BONUS[qualifying], exp) in row["payout_breakdown"]["formula"]
    r = client.post("/api/admin/claims/%d/paid" % c["id"], json={}, headers=owner_headers)
    assert r.status_code == 200, r.get_json()
    c = claims_on(pol)[0]
    assert c["status"] == "paid" and c["payout"] == exp
    assert c["usd_value"] == exp * c["xanax_price_usd"]
    assert c["loyalty_bonus"] == BONUS[qualifying] and c["base_payout"] == 26


def test_owner_approval_keeps_loyalty_with_odx_override(client, owner_headers):
    p = new_player(50)
    pol = add_policy(p, "weekprot", odx=1)
    c = file_via("keyed", client, owner_headers, p, pol, "xanax", next_t())
    approve_if_needed(client, owner_headers, c, odx="off")
    c = claims_on(pol)[0]
    assert c["payout"] == 31 + 2 and bd_of(c)["loyalty_bonus"] == 2
    p = new_player(25)
    pol = add_policy(p, "weekprot", odx=0)
    c = file_via("keyed", client, owner_headers, p, pol, "xanax", next_t())
    approve_if_needed(client, owner_headers, c, odx="on")
    c = claims_on(pol)[0]
    assert c["payout"] == 37 + 1 and bd_of(c)["loyalty_bonus"] == 1


def test_manual_claim_uses_loyalty_at_claim_time_like_auto(client, owner_headers):
    """A qualifying policy that ends between the overdose and the filing counts for manual claims too."""
    for path in ("keyed", "keyless", "forward_auto", "auto"):
        p = new_player(0)
        # an earlier Single Ecstasy policy (2 h) that ended 1000 s ago: over by claim time, but it ended after the overdose
        add_policy(p, "ecstasy", premium=50, paid_ago=8000, ends_in=-1000, status="expired")
        pol = add_policy(p, "weekprot")
        c = file_via(path, client, owner_headers, p, pol, "xanax", NOW - 2000)
        assert c["payout"] == 33 and bd_of(c)["loyalty_bonus"] == 2, (path, c["payout"])


def test_qualifying_premium_rules(client):
    """Completed claim-free paid policies ended in the last 90 days count; claimed, replaced, refunded, test, unpaid,
    still-active and older-than-90-days policies do not. The claimed policy itself never counts."""
    p = new_player(0)
    add_policy(p, "monthly", premium=20, paid_ago=86400 * 40, ends_in=-86400 * 10, status="expired")      # counts
    add_policy(p, "weekess", premium=11, paid_ago=86400 * 20, ends_in=-86400 * 5, status="expired")       # counts
    add_policy(p, "monthly", premium=40, paid_ago=86400 * 30, ends_in=-86400 * 3, status="expired", claims_used=1)  # claimed
    add_policy(p, "monthly", premium=40, paid_ago=86400 * 30, ends_in=-86400 * 3, status="replaced", replaced=1)
    add_policy(p, "monthly", premium=40, paid_ago=86400 * 30, ends_in=-86400 * 3, status="expired", refund_status="refunded")
    add_policy(p, "monthly", premium=40, paid_ago=86400 * 30, ends_in=-86400 * 3, status="expired", test_mode=1)
    add_policy(p, "monthly", premium=40, paid_ago=86400 * 2, ends_in=86400 * 20, status="active")          # still active
    add_policy(p, "monthly", premium=40, paid_ago=86400 * 120, ends_in=-86400 * 95, status="expired")     # > 90 days
    conn = A.db()
    assert A.loyalty_at(conn, p, NOW) == (31, 1)
    conn.close()
    r = client.post("/api/loyalty/%d" % p, json={"api_key": player_key(p)})
    assert r.status_code == 200 and r.get_json()["tier"] == "Silver" and r.get_json()["bonus_xanax"] == 1


def test_liability_includes_loyalty(client):
    p = new_player(50)
    pol = add_policy(p, "weekprot")
    conn = A.db()
    row = conn.execute("SELECT * FROM policies WHERE id = ?", (pol,)).fetchone()
    assert A.policy_max_claim_payout(conn, row, NOW)[0] == 31 + 2
    conn.close()


# ----------------------------------------------------------------------------- one-time re-price of open claims
def _legacy_open_claim(path, player, pol, payout, bd, status="needs_review", source="manual", created=None):
    conn = sqlite3.connect(path)
    cur = conn.execute("""INSERT INTO claims (policy_id, player_id, event_text, status, created_at, source, drug, od_time,
                               payout, payout_json) VALUES (?, ?, 'x', ?, ?, ?, 'xanax', ?, ?, ?)""",
                       (pol, player, status, created or NOW - 600, source, NOW - 2000, payout, json.dumps(bd)))
    conn.execute("UPDATE policies SET claims_used = claims_used + 1 WHERE id = ?", (pol,))
    conn.commit()
    cid = cur.lastrowid
    conn.close()
    return cid


def test_startup_reprices_open_manual_claims_filed_before_fix():
    d = tempfile.mkdtemp(prefix="od-oib146-")
    path = os.path.join(d, "x.db")
    old_db = A.DB_PATH
    try:
        A.DB_PATH = path
        A.init_db()
        p = new_player(0)
        add_policy(p, "monthly", premium=50, paid_ago=86400 * 40, ends_in=-1000, status="expired")
        pol = add_policy(p, "weekprot")
        conn = A.db()
        row = conn.execute("SELECT * FROM policies WHERE id = ?", (pol,)).fetchone()
        _, old_bd = A.calc_payout(conn, row, "xanax", NOW - 2000)     # old rule: loyalty at the overdose time -> Base
        conn.close()
        assert old_bd["loyalty_bonus"] == 0
        cid = _legacy_open_claim(path, p, pol, 31, old_bd)
        paid_id = _legacy_open_claim(path, p, pol, 31, old_bd, status="paid")
        ovr = dict(old_bd, override=40, total=40)
        ovr_id = _legacy_open_claim(path, p, pol, 40, ovr)
        conn = sqlite3.connect(path)
        conn.execute("DELETE FROM settings WHERE key = ?", (A.OPEN_MANUAL_LOYALTY_KEY,))
        conn.commit()
        conn.close()
        A.init_db()
        rows = {r["id"]: r for r in q("SELECT * FROM claims")}
        assert rows[cid]["payout"] == 33 and rows[cid]["loyalty_bonus"] == 2
        assert rows[paid_id]["payout"] == 31
        assert rows[ovr_id]["payout"] == 40
        assert q("SELECT value FROM settings WHERE key = ?", (A.OPEN_MANUAL_LOYALTY_KEY,))
    finally:
        A.DB_PATH = old_db
        shutil.rmtree(d, ignore_errors=True)
