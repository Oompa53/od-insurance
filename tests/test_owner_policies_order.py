"""t453u: Owner Dashboard Policies list: active policies first, other non-expired policies next,
expired policies at the bottom in chronological order (oldest expiry first)."""
import os
import time

from conftest import A, ROOT

TAG = "OrderT453"
BASE = 4530000


def _insert(n, status, created, paid, end, player_suffix=0):
    cfg = A.POLICIES["weekprot"]
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, payout_version)
               VALUES (?, ?, 'weekprot', ?, 10, 10, ?, ?, ?, 0, 0, ?, ?, ?, ?)""",
            (BASE + n, TAG, cfg["message"], created, end, cfg["max_claims"], status, cfg["hours"], paid,
             A.PAYOUT_VERSION_CURRENT.get("weekprot")))
    conn.close()
    return cur.lastrowid


def _seed():
    now = int(time.time())
    d = 86400
    ids = {}
    # expired policies, inserted out of expiry order, with creation order different from expiry order
    ids["exp_mid"] = _insert(1, "expired", now - 10 * d, now - 10 * d, now - 5 * d)
    ids["exp_old"] = _insert(2, "expired", now - 40 * d, now - 40 * d, now - 33 * d)
    ids["exp_new"] = _insert(3, "expired", now - 8 * d, now - 8 * d, now - 1 * d)
    # active policies (newest id last)
    ids["act_a"] = _insert(4, "active", now - 3 * d, now - 3 * d, now + 4 * d)
    ids["act_b"] = _insert(5, "active", now - 1 * d, now - 1 * d, now + 6 * d)
    # lapsed but still stored 'active' with no end_time in the past? use a past end_time: the on-access sweep will persist it
    ids["exp_lapsed"] = _insert(6, "active", now - 9 * d, now - 9 * d, now - 2 * d)
    # other non-expired, non-active statuses
    ids["pending"] = _insert(7, "pending", now - 600, None, now + 600)
    ids["rejected"] = _insert(8, "rejected", now - 2 * d, now - 2 * d, now + 2 * d)
    ids["replaced"] = _insert(9, "replaced", now - 4 * d, now - 4 * d, now + 1 * d)
    ids["unpaid"] = _insert(10, "unpaid", now - 5 * d, None, now - 4 * d)
    # manually ended coverage: status expired, end_time moved to the manual end moment (3 days ago)
    ids["exp_manual"] = _insert(11, "expired", now - 6 * d, now - 6 * d, now - 3 * d)
    return ids


def _list(client, headers, **q):
    qs = "&".join("%s=%s" % kv for kv in {"q": TAG, "limit": 1000, **q}.items())
    r = client.get("/api/admin/policies?" + qs, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["items"]


def test_active_first_others_middle_expired_bottom_chronological(client, owner_headers):
    ids = _seed()
    items = _list(client, owner_headers)
    got = [p["id"] for p in items]
    assert set(got) == set(ids.values()) - {ids["unpaid"]}   # unpaid hidden by default, as before
    statuses = [p["status"] for p in items]
    tiers = [0 if s == "active" else (2 if s == "expired" else 1) for s in statuses]
    assert tiers == sorted(tiers), statuses
    # active newest first
    assert [i for i in got if i in (ids["act_a"], ids["act_b"])] == [ids["act_b"], ids["act_a"]]
    assert got[:2] == [ids["act_b"], ids["act_a"]]
    # others between, newest first
    mid = [ids["replaced"], ids["rejected"], ids["pending"]]
    assert got[2:5] == [ids["replaced"], ids["rejected"], ids["pending"]], got
    # expired at the bottom, oldest expiry first (the lapsed-but-stored-active one shows as expired)
    assert got[5:] == [ids["exp_old"], ids["exp_mid"], ids["exp_manual"], ids["exp_lapsed"], ids["exp_new"]], got
    assert all(p["status"] == "expired" for p in items[5:])
    ends = [p["end_time"] for p in items[5:]]
    assert ends == sorted(ends)


def test_expired_filter_is_chronological_and_unpaid_filter_unchanged(client, owner_headers):
    ids = _seed()
    exp = _list(client, owner_headers, policy_status="expired")
    exp_ids = [p["id"] for p in exp if p["id"] in ids.values()]
    assert exp_ids == [ids["exp_old"], ids["exp_mid"], ids["exp_manual"], ids["exp_lapsed"], ids["exp_new"]]
    act = [p["id"] for p in _list(client, owner_headers, policy_status="active") if p["id"] in ids.values()]
    assert act == [ids["act_b"], ids["act_a"]]
    unp = [p["id"] for p in _list(client, owner_headers, policy_status="unpaid") if p["id"] in ids.values()]
    assert unp == [ids["unpaid"]]


def test_paging_keeps_global_order(client, owner_headers):
    ids = _seed()
    full = [p["id"] for p in _list(client, owner_headers)]
    paged = []
    for off in range(0, len(full), 3):
        paged += [p["id"] for p in _list(client, owner_headers, limit=3, offset=off)]
    assert paged == full


def test_help_text_describes_new_order():
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    assert "Every policy, newest first." not in html
    assert ("Active policies first (newest first), then other policies, with expired policies at the bottom in "
            "chronological order (oldest expiry first).") in html
