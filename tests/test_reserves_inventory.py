"""t448u: Underwriting & Reserves uses the Xanax held from reserve_status (the same figure At-a-glance shows:
Torn inventory, manual count, or the app's ledger estimate) unless a what-if Xanax amount is typed."""
import time

import pytest

from conftest import A

NOW = int(time.time())
KEYS = ("reserve_source", "reserve_inventory", "reserve_inventory_at", "reserve_inventory_error", "reserve_manual_count",
        "reserve_manual_at", "reserve_manual_ledger", "xanax_price_usd")


def _reset():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM settings WHERE key IN (%s)" % ",".join("?" * len(KEYS)), KEYS)
    conn.close()


def _bad_versions(restore=None):
    """Other test modules leave rows with an unreadable payout_version ('old-rates'), which makes the pre-existing
    liability calculation raise. Neutralise them for the duration of each test here, then put them back."""
    conn = A.db()
    if restore is None:
        rows = [(r["id"], r["payout_version"]) for r in conn.execute("SELECT id, payout_version FROM policies")
                if r["payout_version"] is not None and not str(r["payout_version"]).strip().isdigit()]
        with conn:
            for pid, _ in rows:
                conn.execute("UPDATE policies SET payout_version = NULL WHERE id = ?", (pid,))
        conn.close()
        return rows
    with conn:
        for pid, v in restore:
            conn.execute("UPDATE policies SET payout_version = ? WHERE id = ?", (v, pid))
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _reset()
    saved = _bad_versions()
    yield
    _bad_versions(saved)
    _reset()


def _set(**kv):
    conn = A.db()
    with conn:
        for k, v in kv.items():
            A._set_setting(conn, k, v)
    conn.close()


def _settings_snapshot():
    conn = A.db()
    rows = sorted((r[0], r[1]) for r in conn.execute("SELECT key, value FROM settings"))
    conn.close()
    return rows


def _report(**kw):
    conn = A.db()
    try:
        return A.underwriting_report(conn, int(time.time()), **kw)
    finally:
        conn.close()


def _status():
    conn = A.db()
    try:
        return A.reserve_status(conn, int(time.time()))
    finally:
        conn.close()


def _inventory(n):
    _set(reserve_inventory=n, reserve_inventory_at=int(time.time()))


def _check_math(V, rep):
    avail = V["available_xanax"]
    assert V["max_need_xanax"] == round(rep["liability"]["total_exposure"] + rep["referrals"]["outstanding_xanax"], 2)
    assert V["covers_max"] == (avail >= V["max_need_xanax"])
    assert V["covers_expected"] == (avail >= V["expected_need_xanax"])
    assert V["shortfall_max"] == round(max(0, V["max_need_xanax"] - avail), 2)
    assert V["surplus_max"] == round(max(0, avail - V["max_need_xanax"]), 2)


def test_inventory_count_is_used_automatically():
    _inventory(37)
    st = _status()
    assert st["source"] == "inventory" and st["xanax"] == 37
    rep = _report()
    V = rep["reserves"]
    assert V["data_available"] is True and V["gap"] is None and V["what_if"] is False
    assert V["xanax_reserve"] == 37 and V["held_xanax"] == 37 and V["available_xanax"] == 37
    assert V["held_source"] == "inventory" and V["xanax_used_from"] == "inventory"
    assert "Torn inventory" in V["source"]
    _check_math(V, rep)
    L = rep["liability"]["reserve"]
    assert L["configured"] is True and L["source"] == "inventory" and L["xanax"] == 37
    assert L["covers"] == (37 >= rep["liability"]["total_exposure"])
    assert L["shortfall"] == max(0, rep["liability"]["total_exposure"] - 37)


def test_manual_count_is_used():
    _set(reserve_source="manual", reserve_manual_count=12, reserve_manual_at=NOW)
    conn = A.db()
    with conn:
        A._set_setting(conn, "reserve_manual_ledger", A.reserve_ledger(conn)["xanax"])
    conn.close()
    st = _status()
    assert st["source"] == "manual" and st["xanax"] == 12
    rep = _report()
    V = rep["reserves"]
    assert V["data_available"] is True and V["held_source"] == "manual" and V["available_xanax"] == 12
    assert "manual count" in V["source"]
    _check_math(V, rep)
    assert rep["liability"]["reserve"]["source"] == "manual"


def test_ledger_estimate_is_used_like_at_a_glance():
    _set(reserve_source="ledger")
    st = _status()
    assert st["source"] == "ledger" and st["xanax"] is not None
    rep = _report()
    V = rep["reserves"]
    assert V["data_available"] is True and V["held_source"] == "ledger"
    assert V["available_xanax"] == st["xanax"]
    _check_math(V, rep)


def test_shortfall_when_held_is_below_need():
    _inventory(0)
    rep = _report()
    V = rep["reserves"]
    assert V["available_xanax"] == 0
    assert V["shortfall_max"] == V["max_need_xanax"]
    if V["max_need_xanax"] > 0:
        assert V["covers_max"] is False


def test_what_if_reserve_overrides_without_storing():
    _inventory(37)
    before = _settings_snapshot()
    rep = _report(reserve=5)
    V = rep["reserves"]
    assert V["xanax_reserve"] == 5 and V["available_xanax"] == 5 and V["what_if"] is True
    assert V["xanax_used_from"] == "what-if" and V["source"].startswith("what-if")
    assert V["held_xanax"] == 37          # the held figure is still reported for reference
    _check_math(V, rep)
    L = rep["liability"]["reserve"]
    assert L["source"] == "request" and L["xanax"] == 5
    assert _settings_snapshot() == before


def test_cash_what_if_adds_to_held_at_configured_price():
    _inventory(10)
    _set(xanax_price_usd=500000)
    before = _settings_snapshot()
    V = _report(cash=1000000)["reserves"]
    assert V["cash_in_xanax"] == 2.0 and V["xanax_price_usd"] == 500000
    assert V["available_xanax"] == 12.0 and V["what_if"] is True
    assert V["held_xanax"] == 10 and "cash what-if" in V["source"]
    assert _settings_snapshot() == before
    V = _report(reserve=3, cash=1000000)["reserves"]
    assert V["available_xanax"] == 5.0


def test_default_configured_price_is_820000():
    _inventory(10)
    V = _report(cash=1640000)["reserves"]
    assert V["xanax_price_usd"] == A.DEFAULT_XANAX_PRICE_USD == 820000
    assert V["cash_in_xanax"] == 2.0


def test_fallback_when_no_held_count(monkeypatch):
    monkeypatch.setattr(A, "reserve_status", lambda conn, now=None: {
        "xanax": None, "source": None, "source_label": "not available", "as_of": None})
    rep = _report()
    V = rep["reserves"]
    assert V["data_available"] is False and V["available_xanax"] is None and V["covers_max"] is None
    assert V["gap"] and "inventory" not in V["gap"].lower() or "No Xanax count" in V["gap"]
    assert "No Xanax inventory or cash balance is recorded" not in (V["gap"] or "")
    assert rep["liability"]["reserve"]["configured"] is False
    V2 = _report(reserve=4)["reserves"]
    assert V2["available_xanax"] == 4 and V2["data_available"] is True


def test_endpoint_pulls_inventory_and_what_if(client, owner_headers):
    _inventory(21)
    r = client.get("/api/admin/underwriting", headers=owner_headers)
    assert r.status_code == 200
    V = r.get_json()["reserves"]
    assert V["available_xanax"] == 21 and V["held_source"] == "inventory" and V["data_available"] is True
    r = client.post("/api/admin/underwriting", json={"reserve": 2}, headers=owner_headers)
    assert r.status_code == 200 and r.get_json()["reserves"]["available_xanax"] == 2
    r = client.get("/api/admin/underwriting?reserve=3", headers=owner_headers)
    assert r.get_json()["reserves"]["xanax_used_from"] == "what-if"
    assert client.get("/api/admin/underwriting").status_code == 401
    r = client.get("/api/admin/liability", headers=owner_headers)
    if r.status_code == 200:
        L = r.get_json()["liability"]["reserve"]
        assert L["xanax"] == 21 and L["source"] == "inventory"


def test_frontend_no_stale_gap_text():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    js = (root / "static" / "app.js").read_text()
    assert "Using the Xanax you hold: " in js
    assert "Using your what-if amounts (not saved). " not in js
    assert "No reserve setting is configured" not in js
