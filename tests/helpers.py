"""Small helpers shared by the tests (policies and claims written straight into the temp database)."""
import time

from conftest import A

NOW = int(time.time())
XAN = "You took some Xanax and downed a glass of water. A headache was followed by nausea and vomiting. You overdosed."


def tct(ts):
    return time.strftime("%H:%M:%S - %d/%m/%y", time.gmtime(ts))


def od_event(ts):
    return "%s %s" % (tct(ts), XAN)


def make_policy(player, ptype="weekprot", paid_ago=7200, ends_in=3600 * 24 * 5):
    cfg = A.POLICIES[ptype]
    prem = [p for _, p in A.premium_options(cfg)][0]
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, payout_version)
               VALUES (?, 'P', ?, ?, ?, ?, ?, ?, ?, 0, 0, 'active', ?, ?, ?)""",
            (player, ptype, cfg["message"], prem, prem, NOW - paid_ago - 60, NOW + ends_in, cfg["max_claims"], cfg["hours"],
             NOW - paid_ago, A.PAYOUT_VERSION_CURRENT.get(ptype)))
    conn.close()
    return cur.lastrowid


def live_claims(player):
    conn = A.db()
    rows = [dict(x) for x in conn.execute("SELECT * FROM claims WHERE player_id=? AND status != 'rejected' ORDER BY id", (player,))]
    conn.close()
    return rows
