"""Payout overrides: a big override needs an explicit force; small ones work as before."""
from conftest import A, player_key
from helpers import NOW, live_claims, make_policy, od_event


def _claim(client, p):
    pol = make_policy(p)
    client.post("/api/claim/manual", json={"player_id": p, "policy_id": pol, "event_text": od_event(NOW - 1200)})
    return live_claims(p)[0]["id"]


def test_override_far_above_payout_needs_force(client):
    cid = _claim(client, 7300001)
    conn = A.db()
    with conn:
        ok, msg = A.action_approve_claim(conn, cid, NOW, payout="9999")
    assert not ok and "force" in msg
    with conn:
        ok, msg = A.action_approve_claim(conn, cid, NOW, payout="9999", force=True)
    assert ok, msg
    conn.close()


def test_small_override_allowed(client):
    cid = _claim(client, 7300002)
    conn = A.db()
    with conn:
        ok, msg = A.action_approve_claim(conn, cid, NOW, payout="1")
    conn.close()
    assert ok, msg


def test_override_cap_over_http(client, owner_headers):
    cid = _claim(client, 7300003)
    r = client.post("/api/admin/claims/%d/approve" % cid, headers=owner_headers, json={"payout": "9999"})
    assert r.status_code >= 400 and "force" in r.get_data(as_text=True)
    r = client.post("/api/admin/claims/%d/approve" % cid, headers=owner_headers, json={"payout": "9999", "force_override": True})
    assert r.status_code == 200, r.get_json()


def test_override_route_needs_owner(client):
    cid = _claim(client, 7300004)
    r = client.post("/api/admin/claims/%d/approve" % cid, json={"payout": "9999", "force_override": True, "api_key": player_key(7300004)})
    assert r.status_code in (401, 403)
