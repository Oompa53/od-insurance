"""t392u: policy / payment messages match in any combination of upper and lower case letters."""
import time

import pytest

from conftest import A, player_key
from test_simple_mode import _pay, _pending


def _mix(s):
    """Alternate upper/lower case: 'OD Happy Jump' -> 'oD hApPy JuMp'."""
    out, i = [], 0
    for ch in s:
        if ch.isalpha():
            out.append(ch.lower() if i % 2 == 0 else ch.upper())
            i += 1
        else:
            out.append(ch)
    return "".join(out)


def _swap(s):
    return s.swapcase()


CASES = [(t, m) for t in A.SELLABLE_TYPES for m in [A.POLICIES[t]["message"]]] + \
        [(t, a) for a, t in A.MESSAGE_ALIASES.items()]
VARIANTS = [str.lower, str.upper, _mix, _swap, lambda s: "  " + _mix(s).replace(" ", "   ") + " "]


def _price(t):
    return [p for _, p in A.premium_options(A.POLICIES[t])][0]


def _set_simple():
    conn = A.db()
    with conn:
        A._set_setting(conn, "simple_mode", "1")
        A._set_setting(conn, "unmatched_since", "0")
    conn.close()


def test_normalize_and_match_any_case():
    assert _mix("OD Happy Jump") == "oD hApPy JuMp"
    for t, m in CASES:
        for v in VARIANTS:
            assert A.message_matches_policy(v(m), t), (t, v(m))
            for other in A.SELLABLE_TYPES:
                if other != t:
                    assert not A.message_matches_policy(v(m), other), (other, v(m))


@pytest.mark.parametrize("ptype,msg", CASES)
@pytest.mark.parametrize("variant", range(len(VARIANTS)))
def test_register_accepts_any_case_and_stores_canonical(client, ptype, msg, variant):
    sent = VARIANTS[variant](msg)
    pid = 7950000 + CASES.index((ptype, msg)) * 10 + variant
    price = _price(ptype)
    r = client.post("/api/register", json={"player_id": pid, "api_key": player_key(pid), "policy_type": ptype,
                                           "message": sent, "premium": price, "xanax_sent": price})
    assert r.status_code == 200, (sent, r.get_json())
    conn = A.db()
    row = conn.execute("SELECT policy_type, message FROM policies WHERE player_id = ? ORDER BY id DESC", (pid,)).fetchone()
    conn.close()
    assert row["policy_type"] == ptype and row["message"] == A.POLICIES[ptype]["message"]


def test_register_still_rejects_wrong_message_and_other_policy(client):
    price = _price("fulljump")
    for i, (ptype, msg) in enumerate([("fulljump", "oD hApPy"), ("fulljump", "od stack"), ("weekprot", "Od FuLl"),
                                      ("monthly", "od happy jump")]):
        pid = 7951000 + i
        r = client.post("/api/register", json={"player_id": pid, "api_key": player_key(pid), "policy_type": ptype,
                                               "message": msg, "premium": _price(ptype), "xanax_sent": _price(ptype)})
        assert r.status_code == 400 and "Wrong message" in r.get_json()["error"], (msg, r.get_json())


@pytest.mark.parametrize("ptype,msg", CASES)
@pytest.mark.parametrize("variant", [2, 3])
def test_simple_mode_payment_any_case_creates_policy(ptype, msg, variant):
    _set_simple()
    sent = VARIANTS[variant](msg)
    idx = CASES.index((ptype, msg))
    pid = 7952000 + idx * 10 + variant
    eid = "t392-auto-%d" % pid
    now = int(time.time())
    conn = A.db()
    with conn:
        A.process_events(conn, _pay(eid, pid, _price(ptype), sent, now - 30), now)
    rows = conn.execute("SELECT * FROM policies WHERE player_id = ?", (pid,)).fetchall()
    unm = conn.execute("SELECT COUNT(*) FROM unmatched_payments WHERE event_id = ?", (eid,)).fetchone()[0]
    conn.close()
    assert len(rows) == 1 and rows[0]["policy_type"] == ptype and rows[0]["status"] == "active", sent
    assert rows[0]["message"] == A.POLICIES[ptype]["message"]
    assert unm == 0


@pytest.mark.parametrize("ptype,msg", CASES)
@pytest.mark.parametrize("variant", [2, 3])
def test_pending_policy_matches_payment_any_case(ptype, msg, variant):
    _set_simple()
    sent = VARIANTS[variant](msg)
    idx = CASES.index((ptype, msg))
    pid = 7953000 + idx * 10 + variant
    now = int(time.time())
    rid, price = _pending(pid, ptype, now - 1000)
    conn = A.db()
    with conn:
        act = A.process_events(conn, _pay("t392-pend-%d" % pid, pid, price, sent, now - 900), now)
    row = conn.execute("SELECT * FROM policies WHERE id = ?", (rid,)).fetchone()
    n = conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = ?", (pid,)).fetchone()[0]
    conn.close()
    assert rid in act and row["status"] == "active", sent
    assert n == 1


@pytest.mark.parametrize("ptype,msg", CASES)
def test_unmatched_credit_options_any_case(ptype, msg):
    """Older unmatched rows may hold the message as typed; crediting must still recognise it."""
    _set_simple()
    sent = _mix(msg)
    idx = CASES.index((ptype, msg))
    pid = 7954000 + idx
    now = int(time.time())
    conn = A.db()
    with conn:
        cur = conn.execute("""INSERT INTO unmatched_payments (event_id, sender_id, sender_name, item, qty, message,
                              event_time, status, created_at) VALUES (?, ?, ?, 'Xanax', ?, ?, ?, 'open', ?)""",
                           ("t392-unm-%d" % pid, pid, "Buyer%d" % pid, _price(ptype), sent, now - 60, now))
        uid = cur.lastrowid
    opts, error = A.credit_options(conn, uid, now)
    conn.close()
    assert error is None, error
    assert opts["create"] is not None and opts["create"]["policy_type"] == ptype, (sent, opts.get("create_unavailable"))


def test_unmatched_credit_creates_policy_any_case():
    _set_simple()
    ptype = "fulljump"
    pid = 7954100
    now = int(time.time())
    conn = A.db()
    with conn:
        cur = conn.execute("""INSERT INTO unmatched_payments (event_id, sender_id, sender_name, item, qty, message,
                              event_time, status, created_at) VALUES (?, ?, ?, 'Xanax', ?, ?, ?, 'open', ?)""",
                           ("t392-unm-c", pid, "Buyer", _price(ptype), "oD hApPy JuMp", now - 60, now))
        uid = cur.lastrowid
        res = A.credit_unmatched(conn, uid, now, create=True, confirm=True)
    row = conn.execute("SELECT * FROM policies WHERE player_id = ?", (pid,)).fetchone()
    conn.close()
    assert res["ok"], res
    assert row is not None and row["policy_type"] == ptype and row["message"] == A.POLICIES[ptype]["message"]
