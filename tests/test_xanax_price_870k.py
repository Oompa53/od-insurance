"""Xanax value of $870,000: default price, one-time historical USD migration, and owner reporting."""
import datetime
import json
import os
import time

import pytest

from conftest import A

PRICE = 870_000
OLD = 860_000


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    """A separate database file, so no test rows remain in the shared test database."""
    monkeypatch.setattr(A, "DB_PATH", str(tmp_path / "price870.db"))
    A.init_db()
    return A


def run(sql, args=()):
    conn = A.db()
    try:
        with conn:
            cur = conn.execute(sql, args)
            return cur.lastrowid
    finally:
        conn.close()


def rows(sql, args=()):
    conn = A.db()
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def policy(n, premium=20, paid=None, status="active", **extra):
    paid = int(time.time()) - 60 if paid is None else paid
    cols = dict(player_id=9870000 + n, player_name=f"Price{n}", policy_type="fulljump", message="OD HAPPY JUMP",
                premium=premium, xanax_sent=premium, created_at=paid, end_time=0, max_claims=2,
                status=status, paid_at=paid, test_mode=0, duration_hours=72, multiplier=1)
    cols.update(extra)
    return run(f"INSERT INTO policies ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})", tuple(cols.values()))


def claim(pol, payout, status="paid", price=OLD, source="default", paid=None):
    paid = int(time.time()) - 60 if paid is None else paid
    pid = rows("SELECT player_id FROM policies WHERE id = ?", (pol,))[0]["player_id"]
    return run("""INSERT INTO claims (policy_id, player_id, event_text, status, created_at, source, payout, paid_at,
                                      xanax_price_usd, usd_value, price_source, price_recorded_at)
                  VALUES (?, ?, 'OD', ?, ?, 'auto', ?, ?, ?, ?, ?, ?)""",
               (pol, pid, status, paid, payout, paid if status == "paid" else None,
                price, payout * price if price is not None and payout is not None else None,
                source if price is not None else None, paid if price is not None else None))


def refund(pol, amount=2, status="paid", price=OLD, paid=None):
    paid = int(time.time()) - 60 if paid is None else paid
    pid = rows("SELECT player_id FROM policies WHERE id = ?", (pol,))[0]["player_id"]
    return run("""INSERT INTO policy_refunds (policy_id, player_id, policy_type, amount_xanax, status, created_at,
                                              resolved_at, xanax_price_usd, usd_value, price_source)
                  VALUES (?, ?, 'fulljump', ?, ?, ?, ?, ?, ?, ?)""",
               (pol, str(pid), amount, status, paid, paid if status == "paid" else None,
                price, amount * price if price is not None else None, "default" if price is not None else None))


def referral(n, amount=1, status="paid", price=OLD, paid=None, kind="commission"):
    paid = int(time.time()) - 60 if paid is None else paid
    return run("""INSERT INTO referral_rewards (txn_id, kind, player_id, amount_xanax, status, created_at, paid_at,
                                                xanax_price_usd, usd_value, price_source)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (f"price870-{n}", kind, 9870000 + n, amount, status, paid, paid if status == "paid" else None,
                price, amount * price if price is not None else None, "default" if price is not None else None))


def reset_to_old_price():
    run("DELETE FROM settings WHERE key = ?", (A.XANAX_PRICE_870K_MIGRATION_KEY,))
    run("INSERT OR REPLACE INTO settings (key, value) VALUES ('xanax_price_usd', ?)", (str(OLD),))


def snapshot():
    return {t: rows(f"SELECT * FROM {t} ORDER BY id") for t in ("claims", "policy_refunds", "referral_rewards")} | {
        "settings": rows("SELECT * FROM settings WHERE key IN ('xanax_price_usd', ?) ORDER BY key",
                         (A.XANAX_PRICE_870K_MIGRATION_KEY,))}


def get(client, headers, path):
    r = client.get(path, headers=headers)
    assert r.status_code == 200, (path, r.status_code, r.get_data(as_text=True)[:500])
    return r.get_json()


def test_default_price_and_fresh_database(isolated):
    assert A.DEFAULT_XANAX_PRICE_USD == PRICE
    assert A.configured_xanax_price() == PRICE
    assert rows("SELECT value FROM settings WHERE key = 'xanax_price_usd'") == [{"value": str(PRICE)}]
    assert rows("SELECT value FROM settings WHERE key = ?", (A.XANAX_PRICE_870K_MIGRATION_KEY,))
    run("DELETE FROM settings WHERE key = 'xanax_price_usd'")
    A.init_db()
    assert A.configured_xanax_price() == PRICE
    assert rows("SELECT value FROM settings WHERE key = 'xanax_price_usd'") == []


def test_migration_recalculates_historical_usd_once(isolated, client, owner_headers, monkeypatch):
    p1, p2, p3 = policy(1), policy(2), policy(3)
    c1 = claim(p1, 10)
    c2 = claim(p2, 4, price=900000, source="manual")
    c3 = claim(p3, 3, price=None)
    pending = claim(p1, 7, status="pending", price=None)
    denied = claim(p1, 8, status="rejected", price=None)
    r1 = refund(p1, 2)
    r2 = refund(p2, 2, price=None)
    r3 = refund(p3, 2, status="eligible", price=None)
    w1 = referral(1, 1)
    w2 = referral(2, 2, kind="welcome", price=None)
    w3 = referral(3, 3, status="queued", price=None)
    reset_to_old_price()
    before = snapshot()

    A.init_db()

    assert A.configured_xanax_price() == PRICE
    assert rows("SELECT value FROM settings WHERE key = 'xanax_price_usd'") == [{"value": str(PRICE)}]
    for table, amount, expected in (
        ("claims", "payout", {c1: 10, c2: 4, c3: 3}),
        ("policy_refunds", "amount_xanax", {r1: 2, r2: 2}),
        ("referral_rewards", "amount_xanax", {w1: 1, w2: 2}),
    ):
        for rid, qty in expected.items():
            row = rows(f"SELECT * FROM {table} WHERE id = ?", (rid,))[0]
            assert row[amount] == qty
            assert row["xanax_price_usd"] == PRICE
            assert row["usd_value"] == qty * PRICE

    after = snapshot()
    for table, ids in (("claims", (pending, denied)), ("policy_refunds", (r3,)), ("referral_rewards", (w3,))):
        for rid in ids:
            old = next(r for r in before[table] if r["id"] == rid)
            new = next(r for r in after[table] if r["id"] == rid)
            for field in ("status", "xanax_price_usd", "usd_value", "price_source", "price_recorded_at"):
                assert new[field] == old[field]

    # Preserve payment details while changing only the valuation.
    for table in ("claims", "policy_refunds", "referral_rewards"):
        for old, new in zip(before[table], after[table]):
            for field in ("status", "created_at", "payout", "amount_xanax", "paid_at", "resolved_at"):
                assert old.get(field) == new.get(field)

    A.init_db()
    assert snapshot() == after

    # Later owner changes survive subsequent restarts.
    r = client.post(f"/api/admin/claims/{c1}/price", json={"price": 910000}, headers=owner_headers)
    assert r.status_code == 200, r.get_json()
    run("INSERT OR REPLACE INTO settings (key, value) VALUES ('xanax_price_usd', '880000')")
    later = snapshot()
    A.init_db()
    A.init_db()
    assert snapshot() == later
    assert A.configured_xanax_price() == 880000


def test_market_lookup_does_not_override_configured_price(isolated, monkeypatch):
    monkeypatch.setattr(A, "fetch_xanax_price", lambda *a, **k: 700000)
    p1, p2 = policy(1), policy(2)
    c = claim(p1, 5, status="pending", price=None)
    r = refund(p2, 2, status="eligible", price=None)
    w = referral(1, 1, status="queued", price=None)
    conn = A.db()
    try:
        with conn:
            assert A.action_pay_claim(conn, c, int(time.time()))[0]
            assert A.action_referral_reward(conn, w, "paid", int(time.time()))[0]
    finally:
        conn.close()
    assert A.resolve_hj_refund(r, "pay", now=int(time.time()))[0]
    for table, rid, qty in (("claims", c, 5), ("policy_refunds", r, 2), ("referral_rewards", w, 1)):
        row = rows(f"SELECT * FROM {table} WHERE id = ?", (rid,))[0]
        assert row["xanax_price_usd"] == PRICE and row["usd_value"] == qty * PRICE
        assert row["price_source"] == "default"
    A.init_db()
    assert A.configured_xanax_price() == PRICE


def test_migration_failure_rolls_back_and_retries(isolated):
    p = policy(1)
    claim(p, 2)
    referral(1, 1)
    reset_to_old_price()
    run("""CREATE TRIGGER fail_price_migration BEFORE UPDATE OF usd_value ON referral_rewards
           BEGIN SELECT RAISE(ABORT, 'migration test failure'); END""")
    conn = A.db()
    try:
        with pytest.raises(Exception, match="migration test failure"):
            A.migrate_xanax_price_870k(conn)
    finally:
        conn.close()
    assert A.configured_xanax_price() == OLD
    assert rows("SELECT usd_value FROM claims")[0]["usd_value"] == 2 * OLD
    assert not rows("SELECT value FROM settings WHERE key = ?", (A.XANAX_PRICE_870K_MIGRATION_KEY,))
    run("DROP TRIGGER fail_price_migration")
    A.init_db()
    assert A.configured_xanax_price() == PRICE
    assert rows("SELECT usd_value FROM claims")[0]["usd_value"] == 2 * PRICE


def test_owner_endpoints_use_870000(isolated, client, owner_headers):
    now = int(time.time()) - 60
    old = int(datetime.datetime(2025, 5, 1, 12, tzinfo=datetime.timezone.utc).timestamp())
    p1 = policy(1, premium=20, paid=now)
    p2 = policy(2, premium=10, paid=old, status="expired")
    p3 = policy(3, premium=4, paid=now, status="rejected", refund_status="refunded", refunded_at=now)
    c1 = claim(p1, 5, paid=now)
    c2 = claim(p2, 3, price=750000, source="torn_api", paid=old)
    refund(p1, 2, paid=now)
    referral(1, 1, paid=now)
    reset_to_old_price()
    A.init_db()

    d = get(client, owner_headers, "/api/admin/pnl")
    assert d["xanax_price_usd"] == PRICE
    for kind in ("daily", "weekly", "monthly", "annual"):
        p = d["current"][kind]
        for cat in ("premiums", "claims", "refunds", "referrals", "net"):
            assert p[cat + "_usd"] == p[cat + "_xanax"] * PRICE, (kind, cat, p)
    annual = {p["start_date"]: p for p in d["history"]["annual"]}
    assert annual["2025-01-01"]["premiums_usd"] == 10 * PRICE
    assert annual["2025-01-01"]["claims_usd"] == 3 * PRICE
    total_premiums = sum(p["premiums_usd"] for p in d["history"]["annual"])
    assert total_premiums == 34 * PRICE

    uw = get(client, owner_headers, f"/api/admin/underwriting?cash={PRICE * 3}")["reserves"]
    assert uw["xanax_price_usd"] == PRICE
    assert uw["last_claim_xanax_price_usd"] == PRICE
    assert uw["cash_in_xanax"] == 3.0

    dash = get(client, owner_headers, "/api/admin/dashboard")
    assert dash["stats"]["usd_paid_priced"] == (5 + 3 + 2 + 1) * PRICE
    paid = {c["id"]: c for c in dash["recent_claims"]}
    assert paid[c1]["usd_value"] == 5 * PRICE
    assert paid[c2]["usd_value"] == 3 * PRICE
    assert get(client, owner_headers, "/api/admin/stats")["usd_paid_priced"] == 11 * PRICE

    listing = get(client, owner_headers, "/api/admin/reports")
    assert "all_claims" in [r["name"] for r in listing["reports"]]
    # These reports are denominated in Xanax; revaluation must not change their quantities.
    claims_report = get(client, owner_headers, "/api/admin/reports/all_claims")
    assert claims_report["totals"]["payout"] == 5 + 3
    revenue = get(client, owner_headers, "/api/admin/reports/revenue_vs_payouts")
    assert revenue["totals"]["premiums"] > 0
    assert client.get("/api/admin/pnl").status_code == 401


def test_referral_example_matches_current_price():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "index.html"), encoding="utf-8") as f:
        html = f.read()
    assert "a Xanax market value of $870,000" in html
    assert "$820,000" not in html
    assert "$860,000" not in html
    for text in ("$99.5 million", "$248.8 million", "$497.6 million"):
        assert text in html


def test_fresh_database_runs_both_migrations_in_order(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "DB_PATH", str(tmp_path / "fresh870.db"))
    order = []
    first, second = A.migrate_xanax_price_860k, A.migrate_xanax_price_870k

    def record_first(conn):
        first(conn)
        order.append((860000, A.configured_xanax_price(conn)))

    def record_second(conn):
        second(conn)
        order.append((870000, A.configured_xanax_price(conn)))

    monkeypatch.setattr(A, "migrate_xanax_price_860k", record_first)
    monkeypatch.setattr(A, "migrate_xanax_price_870k", record_second)
    A.init_db()
    assert order == [(860000, 860000), (870000, 870000)]
    assert A.configured_xanax_price() == 870000
    for key, price in ((A.XANAX_PRICE_860K_MIGRATION_KEY, 860000), (A.XANAX_PRICE_870K_MIGRATION_KEY, 870000)):
        saved = json.loads(rows("SELECT value FROM settings WHERE key = ?", (key,))[0]["value"])
        assert saved["price"] == price


@pytest.mark.parametrize("starting_price", [820000, 860000])
def test_existing_database_upgrades_to_870000(isolated, starting_price):
    p = policy(1)
    c = claim(p, 6, price=starting_price)
    r = refund(p, 2, price=starting_price)
    w = referral(1, 1, price=starting_price)
    stored_unpaid = claim(p, 3, status="rejected", price=starting_price, source="manual")
    run("DELETE FROM settings WHERE key = ?", (A.XANAX_PRICE_870K_MIGRATION_KEY,))
    run("INSERT OR REPLACE INTO settings (key, value) VALUES ('xanax_price_usd', ?)", (str(starting_price),))
    if starting_price == 820000:
        run("DELETE FROM settings WHERE key = ?", (A.XANAX_PRICE_860K_MIGRATION_KEY,))
    previous = rows("SELECT value FROM settings WHERE key = ?", (A.XANAX_PRICE_860K_MIGRATION_KEY,))

    A.init_db()

    for table, rid, qty in (("claims", c, 6), ("policy_refunds", r, 2), ("referral_rewards", w, 1),
                            ("claims", stored_unpaid, 3)):
        row = rows(f"SELECT * FROM {table} WHERE id = ?", (rid,))[0]
        assert row["xanax_price_usd"] == 870000
        assert row["usd_value"] == qty * 870000
    assert A.configured_xanax_price() == 870000
    if previous:
        assert rows("SELECT value FROM settings WHERE key = ?", (A.XANAX_PRICE_860K_MIGRATION_KEY,)) == previous
