"""t423u: customer coverage lookup by Torn ID (GET /api/coverage/<torn_id>) and the 'Check your coverage' box."""
import os
import re
import time

import pytest

from conftest import A, ROOT

NOW = int(time.time())
PID = 9700001


def _clear():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM policies WHERE player_id BETWEEN 9700000 AND 9700999")
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _clear()
    yield
    _clear()


def add(pid=PID, ptype="xanax1", status="active", paid=True, ends_in=3600, claims_used=0, test_mode=0,
        refund=None, created_ago=60, mult=1):
    cfg = A.POLICIES[ptype]
    conn = A.db()
    with conn:
        conn.execute(
            """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, has_overdose_x, status, duration_hours, paid_at, multiplier, test_mode, refund_status)
               VALUES (?, 'Secret Name', ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)""",
            (pid, ptype, cfg["message"], cfg["base"] * mult, cfg["base"] * mult, NOW - created_ago, NOW + ends_in,
             cfg["max_claims"], claims_used, status, cfg["hours"], (NOW - 60) if paid else None, mult, test_mode, refund))
    conn.close()


def get(client, tid):
    return client.get("/api/coverage/%s" % tid)


def test_active_policy_fields(client):
    add(ptype="weekprot", mult=2, ends_in=7200)
    r = get(client, PID)
    assert r.status_code == 200
    d = r.get_json()
    assert d["torn_id"] == PID and d["covered"] is True and len(d["active"]) == 1
    p = d["active"][0]
    assert p["policy"] == "Weekly Premium" and p["multiplier"] == 2 and p["status_label"] == "Active"
    assert p["ends_at"] > p["starts_at"] and p["claims_left"] == p["max_claims"] - p["claims_used"]


def test_pending_policy(client):
    add(status="pending", paid=False, ends_in=0)
    d = get(client, PID).get_json()
    assert d["covered"] is False and len(d["pending"]) == 1 and not d["active"]
    assert d["pending"][0]["status_label"] == "Pending payment"
    assert d["pending"][0]["pay_by"] == d["pending"][0]["registered_at"] + A.PENDING_TTL


def test_lapsed_pending_not_shown(client):
    add(status="pending", paid=False, created_ago=A.PENDING_TTL + 60)
    d = get(client, PID).get_json()
    assert d["pending"] == [] and d["active"] == []


def test_recent_ended_only_when_nothing_current(client):
    add(status="expired", ends_in=-3600)
    d = get(client, PID).get_json()
    assert d["covered"] is False and len(d["recent"]) == 1
    add(ends_in=3600)
    d = get(client, PID).get_json()
    assert d["covered"] is True and d["recent"] == []


def test_old_ended_not_shown(client):
    add(status="expired", ends_in=-A.COVERAGE_LOOKUP_RECENT - 3600)
    d = get(client, PID).get_json()
    assert d["recent"] == [] and d["active"] == []


def test_ended_by_time_but_status_still_active(client):
    add(status="active", ends_in=-60)
    d = get(client, PID).get_json()
    assert d["active"] == [] and d["covered"] is False


def test_excludes_test_refunded_replaced(client):
    add(test_mode=1)
    add(refund="refunded")
    add(status="replaced")
    d = get(client, PID).get_json()
    assert d["active"] == [] and d["pending"] == [] and d["recent"] == [] and d["covered"] is False


def test_unknown_id_empty(client):
    d = get(client, 9700999).get_json()
    assert d["active"] == [] and d["pending"] == [] and d["recent"] == [] and d["covered"] is False


@pytest.mark.parametrize("bad", ["abc", "0", "-5", "12.5", "1e3", "12345678901"])
def test_invalid_torn_id(client, bad):
    r = get(client, bad)
    assert r.status_code in (400, 404)
    if r.status_code == 400:
        assert "valid Torn ID" in r.get_json()["error"]


def test_privacy_of_returned_fields(client):
    add()
    add(status="pending", paid=False)
    d = get(client, PID).get_json()
    assert set(d) == {"torn_id", "now", "active", "pending", "recent", "covered"}
    allowed = {"policy", "multiplier", "status", "status_label", "claims_used", "max_claims", "claims_left",
               "starts_at", "ends_at", "dose_cap", "doses_used", "doses_remaining", "registered_at", "pay_by", "premium", "payouts"}
    for group in ("active", "pending", "recent"):
        for p in d[group]:
            assert set(p) <= allowed, set(p) - allowed
    assert "Secret Name" not in r"" .join([]) and b"Secret Name" not in get(client, PID).data


def test_rate_limited(client, monkeypatch):
    monkeypatch.setattr(A, "RATE_LIMIT_ENABLED", True)
    codes = [get(client, PID).status_code for _ in range(25)]
    assert 429 in codes
    assert codes[:20] == [200] * 20


def test_frontend_box_and_csp():
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    js = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
    assert html.index('id="policy-history-section"') < html.index('id="coverage-lookup"') < html.index('id="how-it-works"')
    box = html[html.index('<section id="coverage-lookup"'):html.index('id="how-it-works"')]
    assert 'data-submit="checkCoverage"' in box and 'id="coverage-torn-id"' in box and "Check Coverage" in box
    assert "style=" not in box and "onclick=" not in box
    assert "async function checkCoverage()" in js and "/api/coverage/" in js
    fn = js[js.index("async function checkCoverage()"):js.index("    const REF_STATUS_LABELS = ")]
    assert "fmtTime(" in fn and "esc(" in fn
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)


def test_payout_terms_on_active_policy(client):
    add(ptype="weekprot", mult=2)
    p = get(client, PID).get_json()["active"][0]
    assert p["payouts"] and all(set(x) == {"drug", "standard", "odx"} for x in p["payouts"])
    x = p["payouts"][0]
    assert x["drug"] == "xanax" and x["standard"] > 0 and x["odx"] >= x["standard"]
    add(pid=PID + 1, ptype="weekprot", mult=1)
    one = get(client, PID + 1).get_json()["active"][0]["payouts"][0]
    assert x["standard"] >= 2 * one["standard"]


def test_payout_terms_tiered_and_fulljump(client):
    add(ptype="stackcat")
    p = get(client, PID).get_json()["active"][0]
    assert [x.get("tier") for x in p["payouts"]] == [1, 2, 3, 4]
    add(pid=PID + 1, ptype="fulljump")
    p = get(client, PID + 1).get_json()["active"][0]
    assert [x["drug"] for x in p["payouts"]] == ["xanax", "ecstasy"]


def test_frontend_shows_payout_terms():
    js = open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8").read()
    assert "coveragePayoutLines" in js and "Claim Payout:" in js
