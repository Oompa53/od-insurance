"""t363u: Xanax received without a payment message is recorded as an unmatched payment, and the owner can assign it
to a chosen policy type (dashboard API and CLI) after confirming with the customer."""
import time

from conftest import A


def _nomsg(eid, pid, qty, ts, msg=None):
    text = 'You were sent %dx Xanax from <a href="profiles.php?XID=%d">Buyer%d</a>' % (qty, pid, pid)
    if msg:
        text += " with the message: " + msg
    return {eid: {"timestamp": ts, "event": text}}


def _record(eid, pid, qty, msg=None):
    now = int(time.time())
    conn = A.db()
    with conn:
        A._set_setting(conn, "unmatched_since", "0")
        A.process_events(conn, _nomsg(eid, pid, qty, now - 900, msg), now)
    row = conn.execute("SELECT * FROM unmatched_payments WHERE event_id = ?", (eid,)).fetchone()
    made = conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = ?", (pid,)).fetchone()[0]
    conn.close()
    return row, made


def test_xanax_without_message_is_recorded_unmatched_and_not_auto_created():
    row, made = _record("nomsg-1", 7920001, 2)
    assert row is not None and row["status"] == "open" and not row["message"]
    assert row["sender_id"] == 7920001 and row["qty"] == 2
    assert made == 0   # nothing guessed: waits for the owner


def test_owner_sees_policy_types_for_no_message_payment(client, owner_headers):
    row, _ = _record("nomsg-2", 7920002, 2)
    assert client.get("/api/admin/unmatched/%d/credit-options" % row["id"]).status_code in (401, 403)
    r = client.get("/api/admin/unmatched/%d/credit-options" % row["id"], headers=owner_headers)
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d["create"] is None
    types = {t["policy_type"] for t in d["assign_types"]}
    # 2 Xanax: Happy Jump 1x. Not Single Xanax (1/2/3 -> 1,2,3? checked below against the price lists)
    want = {t for t in A.SELLABLE_TYPES if 2 in [p for _, p in A.premium_options(A.POLICIES[t])]}
    assert types == want and "fulljump" in types
    assert all(t["blocked"] is None for t in d["assign_types"])


def test_owner_assigns_no_message_payment_to_chosen_type_once(client, owner_headers):
    row, _ = _record("nomsg-3", 7920003, 2)
    url = "/api/admin/unmatched/%d/credit" % row["id"]
    assert client.post(url, json={"create": True, "policy_type": "fulljump", "confirm": True}).status_code in (401, 403)
    r = client.post(url, headers=owner_headers, json={"create": True, "policy_type": "fulljump"})
    assert r.status_code == 409 and r.get_json()["needs_confirm"] is True, r.get_json()
    conn = A.db()
    assert conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = 7920003").fetchone()[0] == 0
    conn.close()
    r = client.post(url, headers=owner_headers, json={"create": True, "policy_type": "fulljump", "confirm": True,
                                                      "note": "customer confirmed Happy Jump"})
    assert r.status_code == 200, r.get_json()
    pid = r.get_json()["policy_id"]
    conn = A.db()
    pol = conn.execute("SELECT * FROM policies WHERE id = ?", (pid,)).fetchone()
    u = conn.execute("SELECT * FROM unmatched_payments WHERE id = ?", (row["id"],)).fetchone()
    conn.close()
    assert pol["policy_type"] == "fulljump" and pol["player_id"] == 7920003 and pol["status"] == "active"
    assert pol["premium"] == 2 and pol["message"] == "OD Happy Jump"
    assert u["status"] == "credited" and u["policy_id"] == pid and "assigned to fulljump" in u["note"]
    # cannot be assigned twice
    r2 = client.post(url, headers=owner_headers, json={"create": True, "policy_type": "fulljump", "confirm": True})
    assert r2.status_code == 409
    conn = A.db()
    assert conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = 7920003").fetchone()[0] == 1
    conn.close()


def test_assign_rejects_bad_type_wrong_price_and_retired(client, owner_headers):
    row, _ = _record("nomsg-4", 7920004, 2)
    url = "/api/admin/unmatched/%d/credit" % row["id"]
    for bad in ("nope", "weekly", "monthly"):   # unknown, retired, price 2 is not a Monthly price
        r = client.post(url, headers=owner_headers, json={"create": True, "policy_type": bad, "confirm": True})
        assert r.status_code == 409, (bad, r.get_json())
    conn = A.db()
    assert conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = 7920004").fetchone()[0] == 0
    assert conn.execute("SELECT status FROM unmatched_payments WHERE id = ?", (row["id"],)).fetchone()[0] == "open"
    conn.close()


def test_cli_assigns_no_message_payment_by_type(capsys):
    row, _ = _record("nomsg-5", 7920005, 1)
    rc = A.main(["app.py", "credit-unmatched", str(row["id"]), "type:xanax1"]) if hasattr(A, "main") else None
    if rc is None:
        import subprocess, sys, os
        env = dict(os.environ)
        out = subprocess.run([sys.executable, "app.py", "credit-unmatched", str(row["id"]), "type:xanax1", "--force"],
                             capture_output=True, text=True, env=env, cwd=str(A.ROOT) if hasattr(A, "ROOT") else None)
        rc = out.returncode
    conn = A.db()
    u = conn.execute("SELECT * FROM unmatched_payments WHERE id = ?", (row["id"],)).fetchone()
    pol = conn.execute("SELECT * FROM policies WHERE player_id = 7920005").fetchall()
    conn.close()
    assert rc == 0 and u["status"] == "credited" and len(pol) == 1 and pol[0]["policy_type"] == "xanax1"
