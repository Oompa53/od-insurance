"""Common misspellings of Ecstasy in payment messages credit a Single Ecstasy policy."""
import sqlite3
import time

import pytest

from conftest import A, player_key
from helpers import tct
from test_simple_mode import _pay, _pending

PID = 9883001
EID = "t483-ecstasy-payment"
MISSPELLINGS = ("ecstacy", "extasy", "extacy", "exstasy", "exstacy", "ecstazy", "ectasy", "ectacy", "ecstsy")


@pytest.fixture(scope="module", autouse=True)
def restore_shared_db():
    A.notify_wait(5)
    saved = sqlite3.connect(":memory:")
    conn = A.db()
    conn.backup(saved)
    conn.close()
    yield
    A.notify_wait(5)
    conn = A.db()
    saved.backup(conn)
    conn.close()
    saved.close()


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(A, "_notify_queue", lambda *a, **k: None)
    recheck_before = list(A._RECHECK_ACTIVATED)
    conn = A.db()
    with conn:
        A._set_setting(conn, "simple_mode", "1")
        A._set_setting(conn, "unmatched_since", "0")
    try:
        yield conn
    finally:
        conn.rollback()
        with conn:
            conn.execute("DELETE FROM processed_events WHERE event_id LIKE 't483-%' OR policy_id IN "
                         "(SELECT id FROM policies WHERE player_id = ?)", (PID,))
            conn.execute("DELETE FROM unmatched_payments WHERE event_id LIKE 't483-%' OR sender_id = ?", (PID,))
            conn.execute("DELETE FROM policy_snapshots WHERE policy_id IN (SELECT id FROM policies WHERE player_id = ?)", (PID,))
            conn.execute("DELETE FROM claims WHERE player_id = ?", (PID,))
            conn.execute("DELETE FROM policies WHERE player_id = ?", (PID,))
            A._set_setting(conn, A.ECSTASY_RECOVERY_KEY, "1")
        conn.close()
        A._RECHECK_ACTIVATED[:] = recheck_before


def policies(conn):
    return conn.execute("SELECT * FROM policies WHERE player_id = ? ORDER BY id", (PID,)).fetchall()


def unmatched(conn, eid=EID):
    return conn.execute("SELECT * FROM unmatched_payments WHERE event_id = ?", (eid,)).fetchone()


def process(conn, events, now):
    with conn:
        return A.process_events(conn, events, now)


def pending(conn, now, qty=1, ptype="ecstasy"):
    rid, _ = _pending(PID, ptype, now - 1000)
    with conn:
        conn.execute("UPDATE policies SET premium = ?, xanax_sent = ?, multiplier = ? WHERE id = ?",
                     (qty, qty, A._registered_multiplier(ptype, qty), rid))
    return rid


@pytest.mark.parametrize("word", ("ecstasy",) + MISSPELLINGS)
def test_ecstasy_spellings_match_only_single_ecstasy(word):
    for msg in ("OD " + word.upper(), "od " + word, "  oD    " + word.title() + "  ",
                '"OD ' + word + '"', "OD\t" + word + "!"):
        p = A.parse_receive_event(_pay(EID, PID, 1, msg, 0)[EID]["event"])
        assert A.MESSAGE_TO_TYPE.get(p["message"]) == "ecstasy", msg
        assert A.message_matches_policy(msg, "ecstasy"), msg
        for other in A.POLICIES:
            if other != "ecstasy":
                assert not A.message_matches_policy(msg, other), (msg, other)


@pytest.mark.parametrize("suffix", ["", "!", ".", '"'])
def test_same_normalization_as_correct_spelling(suffix):
    for word in ("ECSTASY",) + tuple(w.upper() for w in MISSPELLINGS):
        assert A.message_matches_policy("OD " + word + suffix, "ecstasy")


@pytest.mark.parametrize("suffix", [" 2X", " 3X", " thanks", " OD WEEKLY", "X"])
def test_extra_text_is_treated_like_correct_spelling(suffix):
    expected = A.message_matches_policy("OD ECSTASY" + suffix, "ecstasy")
    for word in MISSPELLINGS:
        assert A.message_matches_policy("OD " + word + suffix, "ecstasy") == expected


@pytest.mark.parametrize("msg", ["ECSTACY", "EXTASY", "thanks OD ECSTACY", "OD ECSTACYX", "OD ECSTAS",
                                 "OD-ECSTACY", "ODECSTACY", "OD WEEKLY ECSTACY", "gift", ""])
def test_non_policy_messages_are_not_ecstasy(msg):
    assert not A.message_matches_policy(msg, "ecstasy")
    assert A.MESSAGE_TO_TYPE.get(A.normalize_message(msg)) != "ecstasy"


@pytest.mark.parametrize("qty", [1, 2, 3])
@pytest.mark.parametrize("simple", [True, False])
def test_pending_ecstasy_policy_is_credited(env, qty, simple):
    conn = env
    now = int(time.time())
    with conn:
        A._set_setting(conn, "simple_mode", "1" if simple else "0")
    rid = pending(conn, now, qty)
    ev = _pay(EID, PID, qty, "OD ECSTACY", now - 900)
    assert process(conn, ev, now) == [rid]
    rows = policies(conn)
    assert len(rows) == 1
    r = rows[0]
    assert (r["id"], r["policy_type"], r["status"], r["premium"], r["xanax_sent"], r["multiplier"]) == \
        (rid, "ecstasy", "active", qty, qty, qty)
    assert r["paid_at"] == now - 900 and r["end_time"] == now - 900 + 7200
    assert r["message"] == "OD ECSTASY"
    assert conn.execute("SELECT policy_id FROM processed_events WHERE event_id = ?", (EID,)).fetchone()[0] == rid
    assert unmatched(conn) is None
    assert process(conn, ev, now + 1) == []
    assert len(policies(conn)) == 1


@pytest.mark.parametrize("qty", [1, 2, 3])
@pytest.mark.parametrize("word", ("ecstasy",) + MISSPELLINGS)
def test_keyless_ecstasy_policy_created_with_amount_multiplier(env, qty, word):
    conn = env
    now = int(time.time())
    ev = _pay(EID, PID, qty, "od " + word, now - 30)
    act = process(conn, ev, now)
    rows = policies(conn)
    assert len(rows) == 1 and act == [rows[0]["id"]]
    r = rows[0]
    assert (r["policy_type"], r["status"], r["premium"], r["xanax_sent"], r["multiplier"]) == \
        ("ecstasy", "active", qty, qty, qty)
    assert r["message"] == "OD ECSTASY" and r["has_overdose_x"] == 0
    assert r["paid_at"] == now - 30 and r["end_time"] == now - 30 + 7200
    assert unmatched(conn) is None
    assert process(conn, ev, now + 1) == []
    assert len(policies(conn)) == 1


@pytest.mark.parametrize("template", [
    '<a href="profiles.php?XID=9883001">Buyer</a> sent you 2x Xanax with the message: OD ECSTACY',
    '<a href="profiles.php?XID=9883001">Buyer</a> sent 2x Xanax to you with the message: od extacy',
])
def test_other_transfer_event_formats(env, template):
    now = int(time.time())
    assert len(process(env, {EID: {"timestamp": now - 30, "event": template}}, now)) == 1
    assert policies(env)[0]["policy_type"] == "ecstasy"
    assert policies(env)[0]["multiplier"] == 2


@pytest.mark.parametrize("msg,ptype", [
    ("OD XANAX1", "xanax1"), ("OD HAPPY JUMP", "fulljump"), ("OD FULL", "fulljump"),
    ("OD WEEK", "weekprot"), ("OD WEEKESS", "weekess"), ("OD MONTHLY", "monthly"),
    ("OD STACKCAT", "stackcat"), ("OD ECSTASY", "ecstasy"),
])
def test_other_policy_messages_unchanged(env, msg, ptype):
    now = int(time.time())
    qty = A.premium_options(A.POLICIES[ptype])[0][1]
    assert len(process(env, _pay(EID, PID, qty, msg, now - 30), now)) == 1
    assert policies(env)[0]["policy_type"] == ptype


@pytest.mark.parametrize("msg", ["OD XANAX", "OD WEEKLY", "ECSTACY", "thanks for the gift"])
def test_unrecognized_transfers_remain_unmatched(env, msg):
    now = int(time.time())
    assert process(env, _pay(EID, PID, 1, msg, now - 900), now) == []
    assert policies(env) == []
    assert unmatched(env)["status"] == "open"


def test_non_xanax_and_invalid_amounts_do_not_activate(env):
    conn = env
    now = int(time.time())
    gift = {EID + "-gift": {"timestamp": now - 900,
            "event": '<a href="profiles.php?XID=9883001">Buyer</a> sent you 1x Beer with the message: happy birthday'}}
    assert process(conn, gift, now) == []
    assert unmatched(conn, EID + "-gift") is None
    wrong_item = {EID + "-item": {"timestamp": now - 900,
            "event": '<a href="profiles.php?XID=9883001">Buyer</a> sent you 1x Beer with the message: OD ECSTACY'}}
    assert process(conn, wrong_item, now) == []
    assert unmatched(conn, EID + "-item")["status"] == "open"
    assert process(conn, _pay(EID, PID, 4, "OD ECSTACY", now - 900), now) == []
    assert unmatched(conn)["status"] == "open"
    assert policies(conn) == []


def test_misspelling_does_not_credit_another_pending_policy(env):
    conn = env
    now = int(time.time())
    rid = pending(conn, now, 1, "xanax1")
    assert process(conn, _pay(EID, PID, 1, "OD ECSTACY", now - 900), now) == []
    assert conn.execute("SELECT status FROM policies WHERE id = ?", (rid,)).fetchone()[0] == "pending"
    assert unmatched(conn)["status"] == "open"


def test_registration_accepts_misspelling_and_stores_canonical(env, client):
    r = client.post("/api/register", json={"player_id": PID, "api_key": player_key(PID), "policy_type": "ecstasy",
                                           "message": "od ecstacy", "premium": 2, "xanax_sent": 2})
    assert r.status_code == 200, r.get_json()
    assert policies(env)[0]["message"] == "OD ECSTASY"


def old_unmatched(conn, monkeypatch, now, qty=2, msg="OD ECSTACY", eid=EID, ago=900):
    """Record a payment as the previous version did, before misspellings were recognized."""
    ev = _pay(eid, PID, qty, msg, now - ago)
    key = A.normalize_message(msg)
    with monkeypatch.context() as m:
        mapping = dict(A.MESSAGE_TO_TYPE)
        for alias in A.ECSTASY_MISSPELLED_MESSAGES:
            mapping.pop(alias, None)
        m.setattr(A, "MESSAGE_TO_TYPE", mapping)
        assert process(conn, ev, now) == []
    assert unmatched(conn, eid)["status"] == "open", key
    return ev


def recover(conn, now):
    with conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (A.ECSTASY_RECOVERY_KEY,))
        return A.recover_misspelled_ecstasy_payments(conn, now)


@pytest.mark.parametrize("has_pending", [True, False])
@pytest.mark.parametrize("qty", [1, 2, 3])
def test_startup_recovers_previous_unmatched_payment_once(env, monkeypatch, has_pending, qty):
    conn = env
    now = int(time.time())
    rid = pending(conn, now, qty) if has_pending else None
    ev = old_unmatched(conn, monkeypatch, now, qty=qty)
    with conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (A.ECSTASY_RECOVERY_KEY,))
    A.init_db()
    rows = policies(conn)
    assert len(rows) == 1
    r = rows[0]
    if rid is not None:
        assert r["id"] == rid
    assert (r["policy_type"], r["status"], r["premium"], r["xanax_sent"], r["multiplier"]) == \
        ("ecstasy", "active", qty, qty, qty)
    assert r["paid_at"] >= now
    u = unmatched(conn)
    assert u["status"] == "credited" and u["policy_id"] == r["id"] and u["resolved_via"] == "auto re-check"
    assert u["message"] == "OD ECSTACY"
    assert conn.execute("SELECT policy_id FROM processed_events WHERE event_id = ?", (EID,)).fetchone()[0] == r["id"]
    assert r["id"] in A._RECHECK_ACTIVATED
    A.init_db()
    assert recover(conn, now + 1) == []
    assert process(conn, ev, now + 2) == []
    assert len(policies(conn)) == 1


@pytest.mark.parametrize("status", ["credited", "refunded", "ignored"])
def test_recovery_leaves_resolved_payments_untouched(env, monkeypatch, status):
    conn = env
    now = int(time.time())
    old_unmatched(conn, monkeypatch, now)
    with conn:
        conn.execute("UPDATE unmatched_payments SET status = ? WHERE event_id = ?", (status, EID))
    before = dict(unmatched(conn))
    assert recover(conn, now) == []
    assert dict(unmatched(conn)) == before
    assert policies(conn) == []


def test_recovery_skips_already_processed_event(env, monkeypatch):
    conn = env
    now = int(time.time())
    old_unmatched(conn, monkeypatch, now)
    rid = pending(conn, now, 2)
    with conn:
        conn.execute("INSERT INTO processed_events (event_id, policy_id, event_time, event_text, processed_at) "
                     "VALUES (?, ?, ?, '', ?)", (EID, rid, now - 900, now))
    assert recover(conn, now) == []
    assert unmatched(conn)["status"] == "open"
    assert policies(conn)[0]["status"] == "pending"


@pytest.mark.parametrize("case", ["wrong_amount", "other_pending", "happy_jump", "later_policy",
                                  "active_ecstasy", "simple_off", "unrelated"])
def test_recovery_leaves_ambiguous_payments_for_owner(env, monkeypatch, case):
    conn = env
    now = int(time.time())
    qty = 4 if case == "wrong_amount" else 2
    msg = "OD UNKNOWN" if case == "unrelated" else "OD ECSTACY"
    if case == "other_pending":
        pending(conn, now, 1, "xanax1")
    old_unmatched(conn, monkeypatch, now, qty=qty, msg=msg)
    if case in ("happy_jump", "later_policy", "active_ecstasy"):
        ptype = "fulljump" if case == "happy_jump" else "ecstasy"
        rid = pending(conn, now, 2, ptype)
        paid = now - 100 if case == "later_policy" else now - 1200
        status = "expired" if case == "later_policy" else "active"
        with conn:
            conn.execute("UPDATE policies SET status = ?, paid_at = ?, end_time = ? WHERE id = ?",
                         (status, paid, now + 3600, rid))
    if case == "simple_off":
        with conn:
            A._set_setting(conn, "simple_mode", "0")
    before = [dict(r) for r in policies(conn)]
    assert recover(conn, now) == []
    assert unmatched(conn)["status"] == "open"
    assert [dict(r) for r in policies(conn)] == before


def test_recovery_runs_only_once_and_owner_can_credit_remaining(env, monkeypatch):
    conn = env
    now = int(time.time())
    with conn:
        A._set_setting(conn, "simple_mode", "0")
    old_unmatched(conn, monkeypatch, now)
    assert recover(conn, now) == []
    with conn:
        A._set_setting(conn, "simple_mode", "1")
        assert A.recover_misspelled_ecstasy_payments(conn, now + 1) == []
    u = unmatched(conn)
    opts, error = A.credit_options(conn, u["id"], now)
    assert error is None and opts["create"]["policy_type"] == "ecstasy"


@pytest.mark.parametrize("word", ("ecstasy",) + MISSPELLINGS)
def test_claim_and_forwarded_events_recognize_ecstasy_spellings(word):
    stamp = tct(int(time.time()) - 60)
    for text in (f"{stamp} You overdosed on some {word} going to the hospital for 2h 0m",
                 f"{stamp} You popped the {word} pill into your mouth. You overdosed."):
        parsed = A.parse_overdose_event(text)
        assert parsed is not None and parsed["drug"] == "ecstasy", text
        fwd = A.parse_forwarded_event(f'<a href="profiles.php?XID={PID}">Buyer</a> sent you an event: {text}')
        assert fwd is not None and fwd["drug"] == "ecstasy", text
