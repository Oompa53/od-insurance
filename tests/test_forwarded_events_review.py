"""OIB-138: owner review of forwarded events needing attention (File claim / Duplicate / Dismiss)."""
import time

import pytest

from conftest import A, player_key
from helpers import tct, make_policy

NOW = int(time.time())
LO, HI = 9730000, 9730999
JER = 4389958
ECSTASY = ("You popped the ecstasy pill into your mouth and downed a glass of water. You felt no pleasure, but instead "
           "a huge headache, followed by nausea and vomiting. You overdosed.")
_seq = [0]


def _clear():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM forwarded_events WHERE sender_id BETWEEN ? AND ? OR sender_id = ?", (LO, HI, JER))
        conn.execute("DELETE FROM claims WHERE player_id BETWEEN ? AND ? OR player_id = ?", (LO, HI, JER))
        conn.execute("DELETE FROM policy_snapshots WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN ? AND ? OR player_id = ?)", (LO, HI, JER))
        conn.execute("DELETE FROM policies WHERE player_id BETWEEN ? AND ? OR player_id = ?", (LO, HI, JER))
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _clear()
    yield
    _clear()


def forwarded_text(sender, sid, od_t, fwd_t, inner=ECSTASY):
    return (f'{tct(fwd_t)} <a href="https://www.torn.com/profiles.php?XID={sid}">{sender}</a> sent you an event: '
            f"{tct(od_t)} {inner}")


def add_forward(sid, policy_id=None, outcome="needs_review", reason=None, sender="JerBearsky", od_ago=3600, fwd_ago=1800):
    _seq[0] += 1
    conn = A.db()
    with conn:
        cur = conn.execute("""INSERT INTO forwarded_events (event_id, sender_id, sender_name, event_time, od_time, drug, raw_text,
                           outcome, reason, policy_id, created_at) VALUES (?, ?, ?, ?, ?, 'ecstasy', ?, ?, ?, ?, ?)""",
                           (f"oib138-{_seq[0]}-{time.time_ns()}", sid, sender, NOW - fwd_ago, NOW - od_ago,
                            forwarded_text(sender, sid, NOW - od_ago, NOW - fwd_ago), outcome,
                            reason or (f"Policy #{policy_id} already has a claim waiting for review." if policy_id else "x"),
                            policy_id, NOW - fwd_ago))
    conn.close()
    return cur.lastrowid


def row(fid):
    conn = A.db()
    r = dict(conn.execute("SELECT * FROM forwarded_events WHERE id = ?", (fid,)).fetchone())
    conn.close()
    return r


def open_ids(client, h, closed=False):
    url = "/api/admin/forwards" + ("?show_closed=1" if closed else "")
    return {x["id"]: x for x in client.get(url, headers=h).get_json()}


def dash_forward_ids(client, h):
    return {x["id"] for x in client.get("/api/admin/dashboard", headers=h).get_json()["forwards"]}


def claims_for(pid):
    conn = A.db()
    rows = [dict(x) for x in conn.execute("SELECT * FROM claims WHERE player_id = ? ORDER BY id", (pid,))]
    conn.close()
    return rows


def test_columns_added():
    conn = A.db()
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(forwarded_events)")}
    conn.close()
    assert {"resolved_at", "resolved_note", "resolution", "resolved_via"} <= cols
    A.init_db()   # idempotent


def test_unauthenticated_and_player_rejected(client):
    fid = add_forward(9730001)
    for action in ("duplicate", "dismiss", "file_claim"):
        assert client.post(f"/api/admin/forwards/{fid}/{action}", json={}).status_code == 401
        assert client.post(f"/api/admin/forwards/{fid}/{action}", json={"api_key": player_key(9730001)}).status_code == 403
        assert client.post(f"/api/admin/forwards/{fid}/{action}", json={}, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert row(fid)["resolved_at"] is None


def test_unknown_action_404(client, owner_headers):
    fid = add_forward(9730002)
    assert client.post(f"/api/admin/forwards/{fid}/explode", json={}, headers=owner_headers).status_code == 404


def test_duplicate_closes_and_show_closed(client, owner_headers):
    fid = add_forward(9730003)
    assert fid in open_ids(client, owner_headers)
    assert fid in dash_forward_ids(client, owner_headers)
    r = client.post(f"/api/admin/forwards/{fid}/duplicate", json={"note": "same OD as claim #1"}, headers=owner_headers)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["message"] == f"Forwarded event #{fid} marked as a duplicate."
    x = row(fid)
    assert x["resolution"] == "duplicate" and x["resolved_at"] and x["resolved_note"] == "same OD as claim #1"
    assert x["outcome"] == "needs_review"   # original outcome kept
    assert fid not in open_ids(client, owner_headers)
    assert fid not in dash_forward_ids(client, owner_headers)
    closed = open_ids(client, owner_headers, closed=True)
    assert fid in closed and closed[fid]["resolution"] == "duplicate" and closed[fid]["open"] is False
    assert fid in {y["id"] for y in client.get("/api/admin/forwards?which=all", headers=owner_headers).get_json()}


def test_dismiss_closes(client, owner_headers):
    fid = add_forward(9730004, outcome="error", reason="Could not process this forward: ValueError")
    r = client.post(f"/api/admin/forwards/{fid}/dismiss", json={"note": "not covered"}, headers=owner_headers)
    assert r.status_code == 200
    x = row(fid)
    assert x["resolution"] == "dismissed" and x["resolved_note"] == "not covered"
    assert fid not in dash_forward_ids(client, owner_headers)
    assert fid in open_ids(client, owner_headers, closed=True)


def test_double_action_rejected(client, owner_headers):
    fid = add_forward(9730005)
    assert client.post(f"/api/admin/forwards/{fid}/dismiss", json={}, headers=owner_headers).status_code == 200
    for action in ("duplicate", "dismiss", "file_claim"):
        r = client.post(f"/api/admin/forwards/{fid}/{action}", json={}, headers=owner_headers)
        assert r.status_code == 409
        assert "already closed" in r.get_json()["error"]
    assert row(fid)["resolution"] == "dismissed"
    filed = add_forward(9730006, outcome="filed")
    assert client.post(f"/api/admin/forwards/{filed}/duplicate", json={}, headers=owner_headers).status_code == 409
    assert client.post("/api/admin/forwards/99999999/duplicate", json={}, headers=owner_headers).status_code == 404


def test_file_claim_by_hand(client, owner_headers):
    pid = 9730010
    pol = make_policy(pid, "fulljump", paid_ago=7200, ends_in=3600 * 60)
    fid = add_forward(pid, policy_id=pol)
    r = client.post(f"/api/admin/forwards/{fid}/file_claim", json={"note": "checked"}, headers=owner_headers)
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    cl = claims_for(pid)
    assert len(cl) == 1 and d["claim_id"] == cl[0]["id"] and d["outcome"] == "filed"
    assert cl[0]["drug"] == "ecstasy" and cl[0]["policy_id"] == pol
    x = row(fid)
    assert x["outcome"] == "filed" and x["claim_id"] == cl[0]["id"] and x["resolution"] == "filed"
    assert x["resolved_note"] == "checked" and x["resolved_at"]
    assert fid not in dash_forward_ids(client, owner_headers)
    assert f"Claim #{cl[0]['id']}" in d["message"]


def test_file_claim_merges_existing(client, owner_headers):
    pid = 9730020
    pol = make_policy(pid, "fulljump", paid_ago=7200, ends_in=3600 * 60)
    f1 = add_forward(pid, policy_id=pol)
    assert client.post(f"/api/admin/forwards/{f1}/file_claim", json={}, headers=owner_headers).status_code == 200
    cid = claims_for(pid)[0]["id"]
    f2 = add_forward(pid, policy_id=pol)   # same overdose time forwarded again
    r = client.post(f"/api/admin/forwards/{f2}/file_claim", json={"policy_id": pol}, headers=owner_headers)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["outcome"] == "merged" and r.get_json()["claim_id"] == cid
    assert len(claims_for(pid)) == 1
    x = row(f2)
    assert x["outcome"] == "merged" and x["claim_id"] == cid


def test_file_claim_bad_policy(client, owner_headers):
    pid = 9730030
    pol = make_policy(pid, "fulljump", paid_ago=7200, ends_in=3600 * 60)
    other = make_policy(9730031, "fulljump", paid_ago=7200, ends_in=3600 * 60)
    fid = add_forward(pid)   # no policy on the row
    r = client.post(f"/api/admin/forwards/{fid}/file_claim", json={}, headers=owner_headers)
    assert r.status_code == 400
    r = client.post(f"/api/admin/forwards/{fid}/file_claim", json={"policy_id": "abc"}, headers=owner_headers)
    assert r.status_code == 400
    r = client.post(f"/api/admin/forwards/{fid}/file_claim", json={"policy_id": 99999999}, headers=owner_headers)
    assert r.status_code == 404
    r = client.post(f"/api/admin/forwards/{fid}/file_claim", json={"policy_id": other}, headers=owner_headers)
    assert r.status_code == 409 and "another player" in r.get_json()["error"]
    assert row(fid)["resolved_at"] is None and row(fid)["outcome"] == "needs_review"
    assert claims_for(pid) == []
    r = client.post(f"/api/admin/forwards/{fid}/file_claim", json={"policy_id": f"#{pol}"}, headers=owner_headers)
    assert r.status_code == 200, r.get_json()


def test_jerbearsky_two_duplicates_drop_badge(client, owner_headers):
    pol = make_policy(JER, "fulljump", paid_ago=7200, ends_in=3600 * 60)
    before = dash_forward_ids(client, owner_headers)
    a = add_forward(JER, policy_id=pol, fwd_ago=600)
    b = add_forward(JER, policy_id=pol, fwd_ago=9000)
    assert dash_forward_ids(client, owner_headers) - before == {a, b}
    assert client.post(f"/api/admin/forwards/{a}/duplicate", json={"note": "duplicate of claim #1"}, headers=owner_headers).status_code == 200
    assert client.post(f"/api/admin/forwards/{b}/dismiss", json={}, headers=owner_headers).status_code == 200
    assert dash_forward_ids(client, owner_headers) == before
    assert claims_for(JER) == []


def test_page_has_review_controls():
    html = open(A.__file__.replace("app.py", "index.html")).read()
    js = open(A.__file__.replace("app.py", "static/app.js")).read()
    assert "there are no buttons here" not in html
    assert 'id="dash-forwards-closed"' in html and 'data-change="toggleClosedForwards"' in html
    for label in ("File claim", "Duplicate", "Dismiss"):
        assert f'actBtn("{label}"' in js
    assert "onclick=" not in html
