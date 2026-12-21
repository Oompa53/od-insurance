"""t456u: Owner Dashboard Policies list leaves out OompaX's own expired policies (by player id or name,
including lapsed policies still stored 'active'), while OompaX's active policies stay at the top, other players'
expired policies stay at the bottom (most recent expiry first), rows are never deleted, and reports are unchanged."""
import time

from conftest import A

OWNER = A.OWNER_ID
OTHER = 4560100
D = 86400


def _insert(pid, name, status, created, paid, end, message="OwnExpT456"):
    cfg = A.POLICIES["weekprot"]
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, payout_version)
               VALUES (?, ?, 'weekprot', ?, 10, 10, ?, ?, ?, 0, 0, ?, ?, ?, ?)""",
            (pid, name, message, created, end, cfg["max_claims"], status, cfg["hours"], paid,
             A.PAYOUT_VERSION_CURRENT.get("weekprot")))
    conn.close()
    return cur.lastrowid


def _seed():
    now = int(time.time())
    ids = {}
    # OompaX: one active, expired ones matched by id, by name (different id), and lapsed-but-stored-active
    ids["own_active"] = _insert(OWNER, "OompaX", "active", now - 1 * D, now - 1 * D, now + 6 * D)
    ids["own_pending"] = _insert(OWNER, "OompaX", "pending", now - 600, None, now + 600)
    ids["own_exp_id"] = _insert(OWNER, "OompaX", "expired", now - 9 * D, now - 9 * D, now - 2 * D)
    ids["own_exp_name"] = _insert(OTHER + 50, "  oompax ", "expired", now - 12 * D, now - 12 * D, now - 4 * D)
    ids["own_exp_name2"] = _insert(OTHER + 51, "OOMPAX", "expired", now - 20 * D, now - 20 * D, now - 12 * D)
    # other players
    ids["oth_active"] = _insert(OTHER + 1, "OtherA", "active", now - 2 * D, now - 2 * D, now + 5 * D)
    ids["oth_exp_new"] = _insert(OTHER + 2, "OtherB", "expired", now - 8 * D, now - 8 * D, now - 1 * D)
    ids["oth_exp_mid"] = _insert(OTHER + 3, "OtherC", "expired", now - 10 * D, now - 10 * D, now - 3 * D)
    ids["oth_exp_old"] = _insert(OTHER + 4, "OtherD", "expired", now - 40 * D, now - 40 * D, now - 30 * D)
    ids["oth_replaced"] = _insert(OTHER + 5, "OtherE", "replaced", now - 4 * D, now - 4 * D, now + 1 * D)
    return ids


def _get(client, headers, **q):
    qs = "&".join("%s=%s" % kv for kv in {"limit": 1000, **q}.items())
    r = client.get("/api/admin/policies?" + qs, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _mine(data, ids):
    return [p["id"] for p in data["items"] if p["id"] in set(ids.values())]


def _db_rows(ids):
    conn = A.db()
    rows = conn.execute("SELECT id, status, player_id, player_name FROM policies WHERE id IN (%s)"
                        % ",".join("?" * len(ids)), list(ids)).fetchall()
    conn.close()
    return {r["id"]: (r["status"], r["player_id"], r["player_name"]) for r in rows}


def test_default_list_hides_oompax_expired_keeps_active_and_order(client, owner_headers):
    ids = _seed()
    data = _get(client, owner_headers)
    got = _mine(data, ids)
    hidden = {ids["own_exp_id"], ids["own_exp_name"], ids["own_exp_name2"]}
    assert not hidden & set(got), got
    # OompaX active at the top with the other active policies (newest first)
    assert set(got[:2]) == {ids["own_active"], ids["oth_active"]}, got
    assert all(p["status"] == "active" for p in data["items"][:2])
    # other players' expired at the bottom, most recent expiry first
    assert got[-3:] == [ids["oth_exp_new"], ids["oth_exp_mid"], ids["oth_exp_old"]], got
    assert set(got) == set(ids.values()) - hidden
    # rows are not deleted
    rows = _db_rows(ids.values())
    assert len(rows) == len(ids)
    assert all(rows[i][0] == "expired" for i in hidden)


def test_expired_filter_hides_oompax_expired(client, owner_headers):
    ids = _seed()
    data = _get(client, owner_headers, policy_status="expired")
    got = _mine(data, ids)
    assert got == [ids["oth_exp_new"], ids["oth_exp_mid"], ids["oth_exp_old"]], got
    assert all(p["status"] == "expired" for p in data["items"])
    # searching OompaX by name does not bring the expired ones back
    byname = _get(client, owner_headers, q="OompaX")
    assert not ({ids["own_exp_id"], ids["own_exp_name"], ids["own_exp_name2"]} & {p["id"] for p in byname["items"]})
    assert ids["own_active"] in {p["id"] for p in byname["items"]}
    # OompaX active filter still shows the active one
    act = _get(client, owner_headers, policy_status="active")
    assert ids["own_active"] in {p["id"] for p in act["items"]}


def test_lapsed_stored_active_oompax_hidden_directly():
    """Before the sweep persists it, a lapsed OompaX policy still stored 'active' is hidden from the owner list."""
    now = int(time.time())
    lap_own = _insert(OWNER, "OompaX", "active", now - 9 * D, now - 9 * D, now - 2 * D)
    lap_oth = _insert(OTHER + 9, "OtherL", "active", now - 9 * D, now - 9 * D, now - 2 * D + 60)
    flt = {"limit": 1000, "offset": 0}
    conn = A.db()
    try:
        owner = A.query_policies(conn, now, flt, owner_list=True)
        plain = A.query_policies(conn, now, flt)
    finally:
        conn.close()
    oids = [p["id"] for p in owner["items"]]
    pids = [p["id"] for p in plain["items"]]
    assert lap_own not in oids and lap_own in pids
    assert lap_oth in oids and lap_oth in pids
    assert owner["total"] == plain["total"] - _oompax_expired_count(now)


def _oompax_expired_count(now):
    conn = A.db()
    n = conn.execute("""SELECT COUNT(*) FROM policies p WHERE (p.status = 'expired' OR (p.status = 'active' AND p.end_time > 0
                        AND p.end_time <= ?)) AND (p.player_id = ? OR LOWER(TRIM(COALESCE(p.player_name, ''))) = 'oompax')
                        AND p.status != 'unpaid'""", (now, OWNER)).fetchone()[0]
    conn.close()
    return n


def test_total_and_paging_match_filtered_rows(client, owner_headers):
    ids = _seed()
    for q in ({}, {"policy_status": "expired"}):
        full = _get(client, owner_headers, **q)
        assert full["total"] == len(full["items"]) or full["total"] >= len(full["items"])
        paged, off = [], 0
        while True:
            page = _get(client, owner_headers, limit=2, offset=off, **q)
            assert page["total"] == full["total"]
            assert page["limit"] == 2 and page["offset"] == off
            paged += [p["id"] for p in page["items"]]
            off += 2
            if off >= full["total"]:
                break
        assert paged == [p["id"] for p in full["items"]]
        assert not ({ids["own_exp_id"], ids["own_exp_name"], ids["own_exp_name2"]} & set(paged))
    # the unfiltered endpoint total excludes exactly OompaX's expired policies
    now = int(time.time())
    conn = A.db()
    try:
        plain = A.query_policies(conn, now, {"limit": 1000, "offset": 0})
    finally:
        conn.close()
    full = _get(client, owner_headers)
    assert plain["total"] - full["total"] == _oompax_expired_count(now) >= 3


def test_reports_still_include_oompax_expired(client, owner_headers):
    ids = _seed()
    now = int(time.time())
    conn = A.db()
    try:
        rep = A.query_policies(conn, now, {"limit": 1000, "offset": 0, "policy_status": "expired"})
    finally:
        conn.close()
    got = {p["id"] for p in rep["items"]}
    assert {ids["own_exp_id"], ids["own_exp_name"], ids["own_exp_name2"]} <= got
