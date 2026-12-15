"""Owner report: referrals grouped by faction (dashboard report, CSV and CLI). Owner only."""
import os
import subprocess
import sys
import time

from conftest import A, ROOT
from helpers import NOW, make_policy

ALPHA, BETA = 99001, 99002


def _exec(sql, args=()):
    conn = A.db()
    with conn:
        cur = conn.execute(sql, args)
    conn.close()
    return cur.lastrowid


def _policy(player, faction_id, faction_name, premium=None, paid_ago=7200):
    pid = make_policy(player, paid_ago=paid_ago)
    _exec("UPDATE policies SET faction_id = ?, faction_name = ?, premium = COALESCE(?, premium) WHERE id = ?",
          (faction_id, faction_name, premium, pid))
    return pid


def _refer(referred, referring=7800999, registered_at=None):
    return _exec("INSERT INTO referrals (referring_id, referred_id, code, registered_at, status) VALUES (?, ?, 'CODE', ?, 'active')",
                 (referring, referred, registered_at or NOW - 3600))


def _setup():
    if getattr(_setup, "done", False):
        return
    # Alpha: two referred customers, 3 policies (premium 20 each), one old policy, a commission, a paid claim
    r1 = _refer(7800001); _refer(7800002)
    p1 = _policy(7800001, ALPHA, "Alpha", 20)
    _policy(7800001, ALPHA, "Alpha", 20)
    _policy(7800002, ALPHA, "Alpha", 20)
    _policy(7800002, ALPHA, "Alpha", 20, paid_ago=400 * 86400)   # outside a 30-day range
    _exec("""INSERT INTO referral_commissions (referral_id, referring_id, referred_id, policy_id, premium, amount_hundredths, status, created_at)
             VALUES (?, 7800999, 7800001, ?, 20, 250, 'credited', ?)""", (r1, p1, NOW - 600))
    _exec("""INSERT INTO claims (policy_id, player_id, event_text, status, created_at, source, payout, paid_at)
             VALUES (?, 7800001, 'x', 'paid', ?, 'manual', 31, ?)""", (p1, NOW - 500, NOW - 400))
    # Beta: one referred customer who later left the faction (newest policy says faction 0) -> unknown group
    _refer(7800003)
    _policy(7800003, BETA, "Beta", 11)
    _policy(7800003, 0, None, 11)
    # Beta: a referred customer still in Beta, with a welcome reward paid and a queued one
    _refer(7800004)
    _policy(7800004, BETA, "Beta", 11)
    _exec("INSERT INTO referral_rewards (txn_id, kind, player_id, amount_xanax, status, created_at, paid_at) VALUES ('t340-w1', 'welcome', 7800004, 2, 'paid', ?, ?)", (NOW - 900, NOW - 800))
    _exec("INSERT INTO referral_rewards (txn_id, kind, player_id, amount_xanax, status, created_at) VALUES ('t340-c1', 'commission', 7800004, 3, 'queued', ?)", (NOW - 700,))
    # a referred customer with no policy at all -> unknown group; a non-referred buyer -> not in the report
    _refer(7800005)
    _policy(7800006, ALPHA, "Alpha", 500)
    _setup.done = True


def _rows(client, headers, qs=""):
    r = client.get("/api/admin/reports/faction_referrals" + qs, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_report_is_listed_and_owner_only(client, owner_headers):
    names = [x["name"] for x in client.get("/api/admin/reports", headers=owner_headers).get_json()["reports"]]
    assert "faction_referrals" in names
    assert client.get("/api/admin/reports/faction_referrals").status_code == 401
    assert client.get("/api/admin/export/faction_referrals.csv").status_code == 401


def test_grouping_all_time(client, owner_headers):
    _setup()
    rep = _rows(client, owner_headers)
    by = {r["faction_id"]: r for r in rep["rows"]}
    a, b, u = by[ALPHA], by[BETA], by[None]
    assert a["faction_name"] == "Alpha" and a["referred_customers"] == 2 and a["policies"] == 4 and a["premiums_xanax"] == 80
    assert a["commissions_credited_xanax"] == "2.50" and a["claims_paid"] == 1 and a["claims_paid_xanax"] == 31
    assert b["referred_customers"] == 1 and b["policies"] == 1 and b["premiums_xanax"] == 11
    assert b["rewards_paid_xanax"] == 2 and b["rewards_queued_xanax"] == 3
    assert u["faction_name"] == "No faction / unknown"
    assert u["referred_customers"] >= 2 and u["policies"] >= 2 and u["premiums_xanax"] >= 22   # left Beta + no policy
    assert rep["rows"][-1]["faction_id"] is None                                               # unknown listed last
    assert rep["totals"]["premiums_xanax"] == sum(r["premiums_xanax"] for r in rep["rows"])
    assert all(r["premiums_xanax"] != 500 for r in rep["rows"])                               # non-referred buyer excluded


def test_date_range(client, owner_headers):
    _setup()
    day = time.strftime("%Y-%m-%d", time.gmtime(NOW - 30 * 86400))
    rep = _rows(client, owner_headers, "?from=" + day)
    a = {r["faction_id"]: r for r in rep["rows"]}[ALPHA]
    assert a["policies"] == 3 and a["premiums_xanax"] == 60


def test_csv_export(client, owner_headers):
    _setup()
    r = client.get("/api/admin/export/faction_referrals.csv", headers=owner_headers)
    assert r.status_code == 200 and "faction_name" in r.get_data(as_text=True) and "Alpha" in r.get_data(as_text=True)


def test_cli_faction_report():
    _setup()
    env = dict(os.environ, NOTIFY_DISABLE="all")
    out = subprocess.run([sys.executable, str(ROOT / "app.py"), "faction-report", "30"], capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "Last 30 days" in out.stdout and "Alpha" in out.stdout and "No faction / unknown" in out.stdout
    bad = subprocess.run([sys.executable, str(ROOT / "app.py"), "faction-report", "abc"], capture_output=True, text=True, env=env, timeout=120)
    assert bad.returncode == 1 and "Usage" in bad.stdout
