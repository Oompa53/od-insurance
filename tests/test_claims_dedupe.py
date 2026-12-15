"""One overdose can only ever be claimed (and paid) once, whatever path it comes in by."""
import threading

from conftest import A, player_key
from helpers import NOW, XAN, live_claims, make_policy, od_event

OD = NOW - 1200


def post(client, **kw):
    r = client.post("/api/claim/manual", json=kw)
    return r.status_code, r.get_json()


def test_same_overdose_twice_keyed(client):
    p = 7200001
    pol = make_policy(p)
    post(client, api_key=player_key(p), policy_id=pol, event_text=od_event(OD))
    code, body = post(client, api_key=player_key(p), policy_id=pol, event_text=od_event(OD + 120))
    assert len(live_claims(p)) == 1
    assert body.get("already_filed"), body


def test_keyless_then_keyed(client):
    p = 7200002
    pol = make_policy(p)
    post(client, player_id=p, event_text=od_event(OD))
    code, body = post(client, api_key=player_key(p), policy_id=pol, event_text=od_event(OD))
    assert len(live_claims(p)) == 1
    assert body.get("already_filed"), body


def test_keyless_after_approval_is_blocked(client):
    p = 7200003
    pol = make_policy(p)
    post(client, player_id=p, policy_id=pol, event_text=od_event(OD))
    conn = A.db()
    with conn:
        conn.execute("UPDATE claims SET status='pending' WHERE player_id=?", (p,))
    conn.close()
    code, body = post(client, player_id=p, policy_id=pol, event_text=od_event(OD))
    assert len(live_claims(p)) == 1
    assert body.get("already_filed"), body


def test_concurrent_submissions_make_one_claim():
    p = 7200004
    pol = make_policy(p)
    codes, errors = [], []

    def worker():
        try:
            r = A.app.test_client().post("/api/claim/manual", json={"api_key": player_key(p), "policy_id": pol, "event_text": od_event(OD)})
            codes.append(r.status_code)
        except Exception as e:  # pragma: no cover - reported below
            errors.append(repr(e))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert 500 not in codes
    assert len(live_claims(p)) == 1


def test_pay_time_refuses_a_second_payout(client):
    p = 7200005
    pol = make_policy(p)
    post(client, api_key=player_key(p), policy_id=pol, event_text=od_event(OD))
    conn = A.db()
    with conn:   # a legacy duplicate already in the database
        conn.execute("""INSERT INTO claims (policy_id, player_id, event_text, status, created_at, source, drug, od_time, payout)
                        VALUES (?, ?, ?, 'pending', ?, 'manual', 'xanax', ?, 30)""", (pol, p, od_event(OD), NOW, OD + 30))
        conn.execute("UPDATE claims SET status='pending' WHERE player_id=?", (p,))
    ids = [r["id"] for r in live_claims(p)]
    assert len(ids) == 2
    with conn:
        ok1, _ = A.action_pay_claim(conn, ids[0], NOW)
    with conn:
        ok2, msg2 = A.action_pay_claim(conn, ids[1], NOW)
    statuses = [r["status"] for r in conn.execute("SELECT status FROM claims WHERE player_id=? ORDER BY id", (p,))]
    conn.close()
    assert ok1 and not ok2 and "already paid" in msg2
    assert statuses == ["paid", "pending"]


def test_unknown_event_text_is_not_a_claim(client):
    p = 7200006
    pol = make_policy(p)
    code, body = post(client, api_key=player_key(p), policy_id=pol, event_text="hello there")
    assert code >= 400
    assert live_claims(p) == []
    assert XAN  # keeps the import used
