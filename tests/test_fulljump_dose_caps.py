"""t425u: back-end only Happy Jump (fulljump) dose caps: 4 Xanax + 1 Ecstasy per policy."""
import hashlib
import os
import time

import pytest

from conftest import A, ROOT, player_key

NOW = int(time.time())
PID = 9710001


def _clear():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM policy_snapshots WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN 9710000 AND 9710999)")
        conn.execute("DELETE FROM claims WHERE player_id BETWEEN 9710000 AND 9710999")
        conn.execute("DELETE FROM od_trackers WHERE player_id BETWEEN 9710000 AND 9710999")
        conn.execute("DELETE FROM policies WHERE player_id BETWEEN 9710000 AND 9710999")
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _clear()
    yield
    _clear()


def make(pid=PID, ptype="fulljump", dose_cap=None, ecstasy_dose_cap=None, base=(10, 5, 0), paid_ago=600, hours=72):
    """Active paid policy with a baseline snapshot (xanax, ecstasy, overdoses)."""
    cfg = A.POLICIES[ptype]
    dc = cfg.get("dose_cap", 0) if dose_cap is None else dose_cap
    ec = cfg.get("ecstasy_dose_cap", 0) if ecstasy_dose_cap is None else ecstasy_dose_cap
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, multiplier, dose_cap, ecstasy_dose_cap)
               VALUES (?, 'HJ', ?, ?, ?, ?, ?, ?, ?, 0, 0, 'active', ?, ?, 1, ?, ?)""",
            (pid, ptype, cfg["message"], cfg["base"], cfg["base"], NOW - paid_ago, NOW - paid_ago + hours * 3600,
             cfg["max_claims"], hours, NOW - paid_ago, dc, ec))
        pid_row = cur.lastrowid
        A.save_policy_snapshot(conn, pid_row, {"overdoses": base[2], "xanax": base[0], "ecstasy": base[1]}, NOW - paid_ago, "activation")
    conn.close()
    return pid_row


def row(policy_id):
    conn = A.db()
    r = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
    conn.close()
    return r


def poll(pid, xanax, ecstasy, overdoses=0):
    conn = A.db()
    with conn:
        A.od_check_player(conn, pid, {"overdoses": overdoses, "xanax": xanax, "ecstasy": ecstasy}, int(time.time()))
    conn.close()


def verify(policy_id, drug, xanax, ecstasy, overdoses=1):
    conn = A.db()
    p = conn.execute("SELECT * FROM policies WHERE id = ?", (policy_id,)).fetchone()
    v, info = A.verify_claim_counters(conn, p, drug, int(time.time()),
                                      stats={"overdoses": overdoses, "xanax": xanax, "ecstasy": ecstasy})
    conn.close()
    return v, info


def test_schema_columns_exist():
    conn = A.db()
    cols = {r[1]: r for r in conn.execute("PRAGMA table_info(policies)")}
    conn.close()
    assert "ecstasy_dose_cap" in cols and "ecstasy_doses_used" in cols
    assert cols["ecstasy_dose_cap"][3] == 1  # NOT NULL


def test_new_fulljump_registration_stores_caps(client):
    r = client.post("/api/register", json={"player_id": PID, "api_key": player_key(PID), "policy_type": "fulljump", "premium": 2, "message": "OD Happy Jump"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json().get("dose_cap") is None  # customer-facing registration response unchanged
    conn = A.db()
    p = conn.execute("SELECT * FROM policies WHERE id = ?", (r.get_json()["policy_id"],)).fetchone()
    conn.close()
    assert p["dose_cap"] == 4 and p["ecstasy_dose_cap"] == 1


def test_other_types_get_no_ecstasy_cap(client):
    r = client.post("/api/register", json={"player_id": PID, "api_key": player_key(PID), "policy_type": "stackcat", "premium": 4, "message": "OD STACKCAT"})
    assert r.status_code == 200, r.get_json()
    conn = A.db()
    p = conn.execute("SELECT * FROM policies WHERE id = ?", (r.get_json()["policy_id"],)).fetchone()
    conn.close()
    assert p["dose_cap"] == 4 and p["ecstasy_dose_cap"] == 0


def test_grandfathered_fulljump_unaffected():
    pid_row = make(dose_cap=0, ecstasy_dose_cap=0)
    poll(PID, 10 + 9, 5 + 3)
    p = row(pid_row)
    assert p["end_reason"] is None and p["end_time"] > NOW
    assert verify(pid_row, "xanax", 19, 5)[0] == "confirmed"
    assert verify(pid_row, "ecstasy", 10, 8)[0] == "confirmed"


def test_fourth_xanax_does_not_end_coverage_and_od_confirmed():
    pid_row = make()
    poll(PID, 14, 5)  # 4 Xanax, no Ecstasy
    p = row(pid_row)
    assert p["doses_used"] == 4 and p["end_reason"] is None and p["end_time"] > NOW
    assert A.status_of(p, int(time.time())) == "active"
    assert verify(pid_row, "xanax", 14, 5)[0] == "confirmed"
    # the Ecstasy is still covered afterwards
    assert verify(pid_row, "ecstasy", 14, 6)[0] == "confirmed"


def test_fifth_xanax_unconfirmed():
    pid_row = make()
    v, info = verify(pid_row, "xanax", 15, 5)
    assert v == "unconfirmed" and info["dose_cap"] == 4 and "dose cap" in info["reason"]


def test_first_ecstasy_confirmed_second_unconfirmed():
    pid_row = make()
    assert verify(pid_row, "ecstasy", 10, 6)[0] == "confirmed"
    v, info = verify(pid_row, "ecstasy", 10, 7)
    assert v == "unconfirmed" and info["ecstasy_dose_cap"] == 1
    assert "Ecstasy 5→7" in info["reason"]


def test_ecstasy_only_does_not_end_coverage():
    pid_row = make()
    poll(PID, 10, 6)
    p = row(pid_row)
    assert p["ecstasy_doses_used"] == 1 and p["end_reason"] is None and p["end_time"] > NOW


def test_both_caps_reached_ends_coverage():
    pid_row = make()
    poll(PID, 14, 5)
    poll(PID, 14, 6)
    p = row(pid_row)
    assert p["end_reason"] == "dose_cap" and p["cap_reached_at"] and p["end_time"] <= int(time.time())
    assert p["doses_used"] == 4 and p["ecstasy_doses_used"] == 1


def test_monotonic_counts():
    pid_row = make()
    poll(PID, 13, 6)
    poll(PID, 11, 5)  # counters going backwards (should not happen) never lower the recorded doses
    p = row(pid_row)
    assert p["doses_used"] == 3 and p["ecstasy_doses_used"] == 1


def test_od_on_fourth_xanax_detected_before_cap_closes():
    pid_row = make()
    conn = A.db()
    with conn:
        conn.execute("INSERT OR REPLACE INTO od_trackers (player_id, overdoses, xanax, ecstasy, checked_at) VALUES (?, 0, 13, 6, ?)", (PID, NOW - 60))
    conn.close()
    poll(PID, 14, 6, overdoses=1)  # same poll: 4th Xanax OD and the Ecstasy dose -> both caps reached
    conn = A.db()
    claims = conn.execute("SELECT * FROM claims WHERE policy_id = ?", (pid_row,)).fetchall()
    conn.close()
    assert len(claims) == 1 and claims[0]["status"] != "rejected"
    p = row(pid_row)  # the OD used the single claim, so coverage is already over (claimed)
    assert p["end_reason"] == "dose_cap" or p["claims_used"] >= p["max_claims"]


def test_after_caps_od_not_covered_and_manual_claim_rejected():
    pid_row = make()
    poll(PID, 14, 6)
    p = row(pid_row)
    later = int(p["end_time"]) + 600  # past the clock slack
    conn = A.db()
    outcome = A.classify_overdose(conn, PID, 2, "xanax", None, later - 10, later, int(time.time()))
    conn.close()
    if outcome is not None:
        assert outcome[0] == "not_covered" and "4 Xanax / 1 Ecstasy dose cap" in outcome[3]
    ok, msg = A.assess_manual_claim(p, {"drug": "xanax", "od_time": later}, later + 60)
    assert ok is False and "4 Xanax / 1 Ecstasy dose cap" in msg


def test_single_cap_policies_unchanged():
    pid_row = make(ptype="stackcat", hours=48)
    poll(PID, 14, 5)
    p = row(pid_row)
    assert p["doses_used"] == 4 and p["end_reason"] == "dose_cap"


def test_coverage_lookup_hides_fulljump_caps(client):
    make()
    d = client.get("/api/coverage/%d" % PID).get_json()
    assert d["covered"] and d["active"][0]["dose_cap"] is None
    make(pid=PID + 1, ptype="monthly", hours=720)
    d = client.get("/api/coverage/%d" % (PID + 1)).get_json()
    assert d["active"][0]["dose_cap"] == 85


def test_customer_history_hides_fulljump_caps():
    pid_row = make()
    poll(PID, 14, 6)
    p = row(pid_row)
    d = A._customer_dose_fields(p, int(time.time()))
    assert d["dose_cap"] is None and d["end_reason"] != "dose_cap"
    assert A._customer_status_label(p, "expired", int(time.time())) == "Expired"
    assert A._dose_fields(p, int(time.time()))["dose_cap"] == 4  # owner view still sees it


def test_frontend_files_unchanged():
    # UI/pricing files must not change for this back-end-only enforcement.
    for name in ("index.html", "static/app.js", "static/tailwind.css"):
        assert os.path.exists(os.path.join(ROOT, name))
    js = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
    assert "ecstasy_dose_cap" not in js
