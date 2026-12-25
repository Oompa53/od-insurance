"""OIB-148: Owner Dashboard Policies table shows each policy's Expiration date and time
(scheduled coverage end = paid_at + the policy's own coverage duration) instead of the Activated time."""
import calendar
import json
import os
import shutil
import subprocess
import time

import pytest

from conftest import A

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = shutil.which("node")
BASE = 9810000
H = 3600
D = 86400


def _src(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
        return fh.read()


def _policies_block(js):
    s = js.index('document.getElementById("dash-policies").innerHTML = dashTable(')
    return js[s:js.index('"No policies match.");', s)]


def _clear():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM policy_snapshots WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN ? AND ?)", (BASE, BASE + 999))
        conn.execute("DELETE FROM claims WHERE player_id BETWEEN ? AND ?", (BASE, BASE + 999))
        conn.execute("DELETE FROM policies WHERE player_id BETWEEN ? AND ?", (BASE, BASE + 999))
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _clear()
    yield
    _clear()


def _insert(pid, ptype, status, created, paid, end, duration_hours=None, end_reason=None, name="ExpCol"):
    cfg = A.POLICIES[ptype]
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, end_reason)
               VALUES (?, ?, ?, ?, 1, 1, ?, ?, ?, 0, 0, ?, ?, ?, ?)""",
            (pid, name, ptype, cfg["message"], created, end, cfg["max_claims"], status,
             cfg["hours"] if duration_hours is None else duration_hours, paid, end_reason))
    conn.close()
    return cur.lastrowid


def _rows(client, headers, **q):
    qs = "&".join("%s=%s" % kv for kv in {"limit": 1000, **q}.items())
    r = client.get("/api/admin/policies?" + qs, headers=headers)
    assert r.status_code == 200, r.get_json()
    return {p["id"]: p for p in r.get_json()["items"]}


def test_policies_table_header_is_expiration():
    block = _policies_block(_src("static/app.js"))
    assert '"Created", "Expiration", "Claims"' in block
    assert '"Activated"' not in block
    # The Policies table header is rendered by static/app.js. index.html only holds the section container;
    # its remaining "Activated" text is the reports Date field filter option, which is unchanged.
    html = _src("index.html")
    assert 'id="dash-policies"' in html
    assert '<option value="activated">Activated</option>' in html


def test_policies_table_cell_renders_expiration_datetime_not_activation():
    block = _policies_block(_src("static/app.js"))
    assert '<td class="od-nowrap">${fmtPolicyTs(p.expiration_at)}</td>' in block
    assert "fmtPolicyTs(p.paid_at)" not in block
    assert "const fmtPolicyTs = fmtCentral;" in _src("static/app.js")


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_expiration_cell_shows_date_and_time_and_dash_when_unactivated():
    js = _src("static/app.js")
    start = js.index("    const tornDate =")
    end = js.index("    function playerLink(")
    exp = calendar.timegm((2026, 12, 27, 16, 45, 0))
    code = ("const INPUT = " + json.dumps([exp, None]) + ";\n" + js[start:end]
            + "\nconsole.log(JSON.stringify(INPUT.map(v => fmtPolicyTs(v))));")
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True, env=dict(os.environ, TZ="UTC"))
    assert json.loads(out.stdout) == ["27/12/26 16:45 TCT / 10:45 CST", "\u2014"]


@pytest.mark.parametrize("ptype,hours", [
    ("xanax1", 2), ("ecstasy", 2), ("stackcat", 48), ("fulljump", 72),
    ("weekprot", 168), ("weekess", 168), ("monthly", 720),
    ("stack48", 48), ("weekly", 168), ("week1", 168),
])
def test_expiration_matches_each_policy_types_coverage_duration(client, owner_headers, ptype, hours):
    assert A.POLICIES[ptype]["hours"] == hours
    now = int(time.time())
    paid = now - 600
    pid = _insert(BASE + 1, ptype, "active", paid - 60, paid, paid + hours * H)
    row = _rows(client, owner_headers)[pid]
    assert row["expiration_at"] == paid + hours * H
    assert row["expiration_at"] == row["end_time"]
    assert row["expiration_at"] != row["paid_at"]


def test_legacy_single_xanax_keeps_its_own_one_hour_duration(client, owner_headers):
    now = int(time.time())
    paid = now - 600
    pid = _insert(BASE + 2, "xanax1", "active", paid - 60, paid, paid + 1 * H, duration_hours=1)
    assert _rows(client, owner_headers)[pid]["expiration_at"] == paid + 1 * H


def test_legacy_paid_policy_without_end_time_falls_back_to_paid_plus_duration(client, owner_headers):
    now = int(time.time())
    paid = now - 2 * H
    pid = _insert(BASE + 3, "fulljump", "expired", paid - 60, paid, 0)
    assert _rows(client, owner_headers, policy_status="expired")[pid]["expiration_at"] == paid + 72 * H


def test_never_activated_policies_have_no_expiration(client, owner_headers):
    now = int(time.time())
    pending = _insert(BASE + 4, "weekprot", "pending", now - 600, None, 0)
    unpaid = _insert(BASE + 5, "monthly", "unpaid", now - 3 * D, None, 0)
    rejected = _insert(BASE + 6, "stackcat", "rejected", now - 2 * H, now - H, 0)   # paid but never activated
    rows_all = {}
    for st in ("pending", "unpaid", "rejected"):
        rows_all.update(_rows(client, owner_headers, policy_status=st))
    for pid in (pending, unpaid, rejected):
        assert pid in rows_all, pid
        assert rows_all[pid]["expiration_at"] is None


def test_early_ended_policies_keep_scheduled_expiration(client, owner_headers):
    now = int(time.time())
    paid = now - 1 * D
    scheduled = paid + 30 * D
    capped = _insert(BASE + 7, "monthly", "expired", paid - 60, paid, now - 2 * H, end_reason="dose_cap")
    manual = _insert(BASE + 8, "monthly", "expired", paid - 60, paid, now - 3 * H, end_reason="manual_end")
    rows = _rows(client, owner_headers, policy_status="expired")
    for pid in (capped, manual):
        assert rows[pid]["expiration_at"] == scheduled
        assert rows[pid]["end_time"] < scheduled   # stored end_time is the early-end moment, unchanged
    assert rows[capped]["end_reason_label"] == "Dose cap reached"
    assert rows[manual]["end_reason_label"] == "Ended manually"


def test_replaced_policy_keeps_its_scheduled_expiration(client, owner_headers):
    now = int(time.time())
    paid = now - 2 * D
    pid = _insert(BASE + 9, "weekess", "replaced", paid - 60, paid, paid + 7 * D)
    assert _rows(client, owner_headers)[pid]["expiration_at"] == paid + 7 * D


def test_expiration_helper_direct():
    now = int(time.time())
    conn = A.db()
    try:
        pid = _insert(BASE + 10, "stackcat", "active", now - 60, now, now + 48 * H)
        r = conn.execute("SELECT * FROM policies WHERE id = ?", (pid,)).fetchone()
        assert A.policy_expiration_at(r) == now + 48 * H
    finally:
        conn.close()
