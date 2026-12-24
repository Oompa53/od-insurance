
"""OIB-142: Owner Dashboard Policies "Doses" column shows Happy Jump coverage as 4 Xanax + 1 Ecstasy."""
import json
import os
import re
import shutil
import subprocess
import time

import pytest

from conftest import A, ROOT, player_key

NOW = int(time.time())
BASE = 9720000


def _clear():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM policy_snapshots WHERE policy_id IN (SELECT id FROM policies WHERE player_id BETWEEN ? AND ?)", (BASE, BASE + 999))
        conn.execute("DELETE FROM claims WHERE player_id BETWEEN ? AND ?", (BASE, BASE + 999))
        conn.execute("DELETE FROM od_trackers WHERE player_id BETWEEN ? AND ?", (BASE, BASE + 999))
        conn.execute("DELETE FROM policies WHERE player_id BETWEEN ? AND ?", (BASE, BASE + 999))
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _clear()
    yield
    _clear()


def make(pid, ptype="fulljump", dose_cap=None, ecstasy_dose_cap=None, doses_used=None, ecstasy_doses_used=None,
         status="active", end_reason=None, paid_ago=600):
    cfg = A.POLICIES[ptype]
    dc = cfg.get("dose_cap", 0) if dose_cap is None else dose_cap
    ec = cfg.get("ecstasy_dose_cap", 0) if ecstasy_dose_cap is None else ecstasy_dose_cap
    hours = cfg["hours"]
    end = NOW - paid_ago + hours * 3600
    if end_reason == "dose_cap":
        end = NOW - 60
    conn = A.db()
    with conn:
        cur = conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, multiplier, dose_cap, ecstasy_dose_cap,
               doses_used, ecstasy_doses_used, end_reason)
               VALUES (?, 'HJD', ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, 1, ?, ?, ?, ?, ?)""",
            (pid, ptype, cfg["message"], cfg["base"], cfg["base"], NOW - paid_ago, end, cfg["max_claims"], status, hours,
             NOW - paid_ago, dc, ec, doses_used, ecstasy_doses_used, end_reason))
        rid = cur.lastrowid
    conn.close()
    return rid


def owner_rows(client, owner_headers):
    r = client.get("/api/admin/policies?limit=200", headers=owner_headers)
    assert r.status_code == 200
    d = r.get_json()
    items = d["items"] if isinstance(d, dict) else d
    return {p["id"]: p for p in items}


def test_fulljump_config_is_4_xanax_1_ecstasy():
    assert A.POLICIES["fulljump"]["dose_cap"] == 4
    assert A.POLICIES["fulljump"]["ecstasy_dose_cap"] == 1


def test_owner_list_happy_jump_rows(client, owner_headers):
    active = make(BASE + 1, doses_used=0, ecstasy_doses_used=0)
    partial = make(BASE + 2, doses_used=3, ecstasy_doses_used=1)
    capped = make(BASE + 3, doses_used=4, ecstasy_doses_used=1, status="expired", end_reason="dose_cap")
    legacy = make(BASE + 4, dose_cap=0, ecstasy_dose_cap=0)
    no_baseline = make(BASE + 5)
    rows = owner_rows(client, owner_headers)
    for rid, xu, eu in ((active, 0, 0), (partial, 3, 1), (capped, 4, 1), (legacy, None, None), (no_baseline, None, None)):
        p = rows[rid]
        assert p["policy_type"] == "fulljump"
        assert p["hj_xanax_cap"] == 4 and p["hj_ecstasy_cap"] == 1, p
        assert p["hj_xanax_used"] == xu and p["hj_ecstasy_used"] == eu, p
    # legacy row keeps its stored caps (grandfathered, no enforcement change); only the display fields fall back
    assert rows[legacy]["dose_cap"] is None
    assert rows[active]["dose_cap"] == 4 and rows[active]["doses_used"] == 0


def test_owner_list_other_policies_unchanged(client, owner_headers):
    ids = {}
    for i, t in enumerate(("xanax1", "ecstasy", "stackcat", "weekprot", "weekess", "monthly")):
        ids[t] = make(BASE + 10 + i, ptype=t)
    rows = owner_rows(client, owner_headers)
    for t, rid in ids.items():
        p = rows[rid]
        assert not any(k.startswith("hj_") for k in p), t
        cap = A.POLICIES[t].get("dose_cap") or 0
        assert p["dose_cap"] == (cap if cap > 0 else None), (t, p["dose_cap"])


def test_customer_endpoints_do_not_expose_happy_jump_doses(client):
    pid = BASE + 30
    make(pid, doses_used=2, ecstasy_doses_used=0)
    h = client.post("/api/history/%d" % pid, json={"api_key": player_key(pid)})
    if h.status_code == 200:
        assert "hj_" not in h.get_data(as_text=True)
    c = client.get("/api/coverage/%d" % pid).get_json()
    assert "hj_" not in json.dumps(c)
    assert c["active"] and c["active"][0]["dose_cap"] is None
    conn = A.db()
    p = conn.execute("SELECT * FROM policies WHERE player_id = ?", (pid,)).fetchone()
    conn.close()
    d = A._customer_dose_fields(p, int(time.time()))
    assert not any(k.startswith("hj_") for k in d)
    assert d["dose_cap"] is None


def _js_cell():
    js = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
    m = re.search(r"const policyDosesCell = p => \{.*?\n      \};", js, re.S)
    assert m, "policyDosesCell helper not found"
    return m.group(0)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_doses_cell_rendering():
    src = _js_cell()
    cases = [
        ({"policy_type": "fulljump", "hj_xanax_cap": 4, "hj_xanax_used": 0, "hj_ecstasy_cap": 1, "hj_ecstasy_used": 0},
         "0 / 4 Xanax used (4 left) · 0 / 1 Ecstasy used (1 left)"),
        ({"policy_type": "fulljump", "hj_xanax_cap": 4, "hj_xanax_used": 3, "hj_ecstasy_cap": 1, "hj_ecstasy_used": 1},
         "3 / 4 Xanax used (1 left) · 1 / 1 Ecstasy used (0 left)"),
        ({"policy_type": "fulljump", "hj_xanax_cap": 4, "hj_xanax_used": 4, "hj_ecstasy_cap": 1, "hj_ecstasy_used": 1},
         "4 / 4 Xanax used (0 left) · 1 / 1 Ecstasy used (0 left)"),
        ({"policy_type": "fulljump", "hj_xanax_cap": 4, "hj_xanax_used": None, "hj_ecstasy_cap": 1, "hj_ecstasy_used": None},
         "— / 4 Xanax used (— left) · — / 1 Ecstasy used (— left)"),
        ({"policy_type": "fulljump", "dose_cap": None},
         "— / 4 Xanax used (— left) · — / 1 Ecstasy used (— left)"),
        ({"policy_type": "monthly", "dose_cap": 85, "doses_used": 10, "doses_remaining": 75}, "10 / 85 used (75 left)"),
        ({"policy_type": "stackcat", "dose_cap": 4, "doses_used": None, "doses_remaining": None}, "— / 4 used (— left)"),
        ({"policy_type": "weekprot", "dose_cap": 21, "doses_used": 21, "doses_remaining": 0}, "21 / 21 used (0 left)"),
        ({"policy_type": "xanax1", "dose_cap": None}, "—"),
        ({"policy_type": "ecstasy", "dose_cap": None}, "—"),
        ({"policy_type": "weekess", "dose_cap": None}, "—"),
    ]
    script = ('const esc = s => String(s).split("&").join("&amp;").split("<").join("&lt;").split(">").join("&gt;");\n'
              + src + "\nconst cases = " + json.dumps([c for c, _ in cases]) + ";\n"
              "console.log(JSON.stringify(cases.map(policyDosesCell)));")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [e for _, e in cases]


def test_policies_table_uses_helper():
    js = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
    assert '<td class="od-nowrap">${policyDosesCell(p)}</td>' in js
