"""Renewal reminders in the customer's policy history and one-click Renew (a normal purchase at today's price)."""
import time

import pytest

from conftest import A, ROOT, player_key
from helpers import make_policy

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")


def _set(pid, **cols):
    conn = A.db()
    with conn:
        for k, v in cols.items():
            conn.execute("UPDATE policies SET %s = ? WHERE id = ?" % k, (v, pid))
    conn.close()


def _policy_ending(player, ptype, seconds_from_now, status="active", mult=None):
    pid = make_policy(player, ptype)
    now = int(time.time())
    _set(pid, end_time=now + seconds_from_now, status=status)
    if mult is not None:
        _set(pid, multiplier=mult)
    return pid


def _history(client, player):
    r = client.post("/api/history/%d" % player, json={"api_key": player_key(player)})
    assert r.status_code == 200
    return {row["id"]: row for row in r.get_json()}


def test_far_from_expiry_has_no_reminder(client):
    p = 7500001
    pid = _policy_ending(p, "weekprot", 5 * 86400)
    row = _history(client, p)[pid]
    assert row["reminder"] is None and row["renewable"] is False


def test_expiring_within_24h_is_renewable_with_same_coverage(client):
    p = 7500002
    pid = _policy_ending(p, "weekprot", 3 * 3600, mult=2)
    row = _history(client, p)[pid]
    assert row["reminder"] == "expiring" and row["renewable"] is True and row["renewal_pending"] is False
    assert row["multiplier"] == 2
    assert row["end_time"] > time.time()


def test_short_policy_window_is_the_last_quarter(client):
    p = 7500003
    early = _policy_ending(p, "xanax1", 50 * 60)
    late = _policy_ending(7500004, "xanax1", 20 * 60)
    assert _history(client, p)[early]["reminder"] is None
    assert _history(client, 7500004)[late]["reminder"] == "expiring"


def test_expired_recently_then_drops_off(client):
    p = 7500005
    recent = _policy_ending(p, "weekprot", -10 * 3600, status="expired")
    rows = _history(client, p)
    assert rows[recent]["reminder"] == "expired" and rows[recent]["renewable"] is True
    p2 = 7500006
    old = _policy_ending(p2, "weekprot", -3 * 86400, status="expired")
    assert _history(client, p2)[old]["reminder"] is None


def test_retired_type_shows_reminder_but_no_renew(client):
    retired = next(k for k, v in A.POLICIES.items() if v.get("retired") and v.get("hours"))
    p = 7500007
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at)
               VALUES (?, 'P', ?, 'x', 1, 1, ?, ?, 1, 0, 0, 'active', ?, ?)""",
            (p, retired, int(time.time()) - 7200, int(time.time()) + 600, A.POLICIES[retired]["hours"], int(time.time()) - 7000))
    conn.close()
    row = _history(client, p)[cur.lastrowid]
    assert row["reminder"] == "expiring" and row["renewable"] is False


def test_renewal_pending_and_renewed_states(client):
    p = 7500008
    old = _policy_ending(p, "weekprot", 2 * 3600)
    r = client.post("/api/register", json=_register_body(p, "weekprot"))
    assert r.status_code == 200, r.get_json()
    new_id = r.get_json()["policy_id"]
    rows = _history(client, p)
    assert rows[old]["reminder"] == "expiring" and rows[old]["renewal_pending"] is True and rows[old]["renewable"] is False
    assert rows[new_id]["status"] == "pending" and rows[new_id]["reminder"] is None
    # once the renewal is paid it replaces the old policy (existing activation rule) and the reminder goes away
    conn = A.db()
    with conn:
        row = conn.execute("SELECT * FROM policies WHERE id = ?", (new_id,)).fetchone()
        now = int(time.time())
        ok, _ = A.activate(conn, row, now, now)
    statuses = {x["id"]: (x["status"], x["end_time"]) for x in conn.execute("SELECT * FROM policies WHERE player_id = ?", (p,))}
    conn.close()
    assert ok
    assert statuses[old][0] == "replaced"
    assert statuses[new_id][0] == "active" and statuses[new_id][1] == now + A.POLICIES["weekprot"]["hours"] * 3600
    rows = _history(client, p)
    assert all(r["reminder"] is None for r in rows.values())


def _register_body(player, ptype, mult=1):
    cfg = A.POLICIES[ptype]
    opts = dict(A.premium_options(cfg))
    premium = opts.get(mult) or list(opts.values())[0]
    return {"player_id": player, "api_key": player_key(player), "policy_type": ptype, "message": cfg["message"],
            "premium": premium, "xanax_sent": premium}


def test_renewal_uses_current_price_and_payout_rules(client):
    p = 7500009
    old = _policy_ending(p, "weekprot", 3600, mult=1)
    _set(old, premium=999, xanax_sent=999, payout_version="old-rates")
    body = _register_body(p, "weekprot")
    stale = dict(body, premium=999, xanax_sent=999)
    assert client.post("/api/register", json=stale).status_code == 400      # yesterday's price is refused
    r = client.post("/api/register", json=body)
    assert r.status_code == 200, r.get_json()
    conn = A.db()
    new = conn.execute("SELECT * FROM policies WHERE id = ?", (r.get_json()["policy_id"],)).fetchone()
    conn.close()
    assert new["premium"] in [x for _, x in A.premium_options(A.POLICIES["weekprot"])]
    assert new["payout_version"] == A.PAYOUT_VERSION_CURRENT.get("weekprot")
    assert new["payout_version"] != "old-rates" and new["status"] == "pending" and new["paid_at"] is None


def test_renewal_still_enforces_purchase_rules(client):
    p = 7500010
    _policy_ending(p, "monthly", 20 * 86400)
    short = _policy_ending(p, "weekprot", -3600, status="expired")
    assert _history(client, p)[short]["renewable"] is True     # display only...
    r = client.post("/api/register", json=_register_body(p, "weekprot"))
    assert r.status_code == 409                                 # ...the server still refuses a shorter Xanax policy


def test_renewal_respects_sales_pause(client):
    p = 7500011
    _policy_ending(p, "weekprot", 3600)
    conn = A.db()
    with conn:
        A.set_sales(conn, False, "Paused for a test.")
    conn.close()
    try:
        assert client.post("/api/register", json=_register_body(p, "weekprot")).status_code == 503
    finally:
        conn = A.db()
        with conn:
            A.set_sales(conn, True, None)
        conn.close()


def test_history_needs_the_players_key(client):
    p = 7500012
    _policy_ending(p, "weekprot", 3600)
    assert client.post("/api/history/%d" % p, json={}).status_code == 401
    assert client.post("/api/history/%d" % p, json={"api_key": player_key(7500013)}).status_code == 403


def test_page_has_reminder_box_and_csp_safe_renew_button():
    assert 'id="policy-reminders"' in HTML
    seg = JS[JS.index("function renderPolicyReminders("):JS.index("async function renewPolicy(")]
    assert 'data-click="renewPolicy"' in seg and "onclick" not in seg and "style=" not in seg
    renew = JS[JS.index("async function renewPolicy("):JS.index("// Dose-capped policies")]
    assert "sendPremium(p.id)" in renew                       # the normal purchase flow
    for stale in ("premium", "payout", "xanax_sent", "price"):
        assert "old." + stale not in renew                    # nothing priced from the old policy
    assert "renewInFlight" in renew                           # no double registration from a double click


def test_owner_daily_summary_lists_expiring_policies():
    conn = A.db()
    txt = A.daily_summary_text(conn, int(time.time()))
    conn.close()
    assert "Policies expiring:" in txt
