"""Owner Dashboard Profit & Loss: daily, weekly, monthly and annual cash-basis totals in TCT (UTC)."""
import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time

import pytest

from conftest import A

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = 9875100
PRICE = 800000


def ts(y, m, d, h=0, mi=0, s=0):
    return int(datetime.datetime(y, m, d, h, mi, s, tzinfo=datetime.timezone.utc).timestamp())


# Wednesday 2026-12-30. Week: Monday 2026-12-28 through Sunday 2027-01-03.
NOW = ts(2026, 12, 30, 12)


def src(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


class Ledger:
    def __init__(self, conn):
        self.conn = conn
        self.n = 0

    def policy(self, premium=20, paid=NOW, status="active", test=0, ptype="weekprot", **extra):
        self.n += 1
        pid = BASE + self.n
        cols = dict(player_id=pid, player_name="PnLTest", policy_type=ptype, message="OD WEEK",
                    premium=premium, xanax_sent=premium, created_at=paid if paid is not None else NOW,
                    end_time=0, max_claims=2, status=status, paid_at=paid, test_mode=test)
        cols.update(extra)
        cur = self.conn.execute(
            f"INSERT INTO policies ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})", tuple(cols.values()))
        return cur.lastrowid, pid

    def claim(self, pol, payout=5, paid=NOW, status="paid", usd=None):
        cur = self.conn.execute(
            """INSERT INTO claims (policy_id, player_id, event_text, status, created_at, payout, paid_at, usd_value)
               VALUES (?, ?, 'pnl test', ?, ?, ?, ?, ?)""",
            (pol[0], pol[1], status, paid, payout, paid, usd))
        return cur.lastrowid

    def refund(self, pol, amount=2, paid=NOW, status="paid", usd=None):
        cur = self.conn.execute(
            """INSERT INTO policy_refunds (policy_id, player_id, policy_type, amount_xanax, status, created_at,
                                           resolved_at, usd_value)
               VALUES (?, ?, 'fulljump', ?, ?, ?, ?, ?)""",
            (pol[0], str(pol[1]), amount, status, paid, paid, usd))
        return cur.lastrowid

    def referral(self, amount=1, paid=NOW, status="paid", kind="commission", usd=None):
        self.n += 1
        cur = self.conn.execute(
            """INSERT INTO referral_rewards (txn_id, kind, player_id, amount_xanax, status, created_at, paid_at, usd_value)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (f"pnl-test-{BASE}-{self.n}", kind, BASE + self.n, amount, status, paid, paid, usd))
        return cur.lastrowid


@pytest.fixture()
def ledger():
    """An isolated in-memory copy, so no P&L test rows remain in the shared test database."""
    source = A.db()
    mem = sqlite3.connect(":memory:")
    mem.row_factory = sqlite3.Row
    try:
        source.backup(mem)
    finally:
        source.close()
    # Remove only financial rows from this private copy to make every expected total exact.
    for table in ("policy_refund_audit", "policy_refunds", "claims", "referral_rewards"):
        mem.execute(f"DELETE FROM {table}")
    mem.execute("UPDATE policies SET test_mode = 1")
    mem.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (A.XANAX_PRICE_SETTING, str(PRICE)))
    mem.commit()
    try:
        yield Ledger(mem)
    finally:
        mem.close()


def pnl(l, now=NOW):
    return A.compute_owner_pnl(l.conn, now)


def test_pnl_requires_owner(client):
    assert client.get("/api/admin/pnl").status_code == 401
    assert client.get("/api/admin/pnl", headers={"Authorization": "Bearer invalid"}).status_code == 401


def test_empty_pnl(ledger):
    d = pnl(ledger)
    assert d["timezone"] == "TCT (UTC)"
    for kind in ("daily", "weekly", "monthly", "annual"):
        p = d["current"][kind]
        assert p["net_xanax"] == 0 and p["net_usd"] == 0
        assert p["margin_pct"] is None
        assert p["policies_count"] == 0
    assert len(d["history"]["daily"]) == 7
    assert len(d["history"]["weekly"]) == 8
    assert len(d["history"]["monthly"]) == 12
    assert [p["start_date"] for p in d["history"]["annual"]] == ["2026-01-01"]


def test_period_boundaries_and_history(ledger):
    l = ledger
    l.policy(1, ts(2026, 12, 30))                 # today, exactly midnight
    l.policy(2, ts(2026, 12, 29, 23, 59, 59))     # yesterday
    l.policy(4, ts(2026, 12, 28))                 # Monday, start of this week
    l.policy(8, ts(2026, 12, 27, 23, 59, 59))     # Sunday, previous week
    l.policy(16, ts(2026, 12, 1))                 # start of this month
    l.policy(32, ts(2026, 11, 30, 23, 59, 59))    # previous month
    l.policy(64, ts(2026, 1, 1))                  # start of this year
    l.policy(128, ts(2025, 12, 31, 23, 59, 59))   # previous year
    l.policy(256, ts(2024, 6, 1))
    l.policy(512, ts(2026, 12, 31))               # future day: not counted
    d = pnl(l)
    c = d["current"]
    assert c["daily"]["premiums_xanax"] == 1
    assert c["weekly"]["premiums_xanax"] == 1 + 2 + 4
    assert c["monthly"]["premiums_xanax"] == 1 + 2 + 4 + 8 + 16
    assert c["annual"]["premiums_xanax"] == 1 + 2 + 4 + 8 + 16 + 32 + 64
    assert [c[k]["policies_count"] for k in ("daily", "weekly", "monthly", "annual")] == [1, 3, 5, 7]

    assert (c["daily"]["start_date"], c["daily"]["end_date"]) == ("2026-12-30", "2026-12-30")
    assert (c["weekly"]["start_date"], c["weekly"]["end_date"]) == ("2026-12-28", "2027-01-03")
    assert (c["monthly"]["start_date"], c["monthly"]["end_date"]) == ("2026-12-01", "2026-12-31")
    assert (c["annual"]["start_date"], c["annual"]["end_date"]) == ("2026-01-01", "2026-12-31")
    assert c["daily"]["label"] == "2026-12-30"
    assert c["weekly"]["label"] == "2026-12-28 – 2027-01-03"

    h = d["history"]
    assert h["daily"][1]["premiums_xanax"] == 2
    assert h["weekly"][1]["premiums_xanax"] == 8
    assert h["monthly"][1]["premiums_xanax"] == 32
    assert [(p["start_date"][:4], p["premiums_xanax"]) for p in h["annual"]] == [
        ("2026", 127), ("2025", 128), ("2024", 256)]
    for k in c:
        assert h[k][0] == c[k]
        assert c[k]["current"] is True


def test_all_categories_use_their_own_payment_dates(ledger):
    l = ledger
    old = ts(2025, 5, 1)
    dates = {
        "today": ts(2026, 12, 30),
        "yesterday": ts(2026, 12, 29, 23, 59, 59),
        "last_week": ts(2026, 12, 27, 23, 59, 59),
        "last_month": ts(2026, 11, 30, 23, 59, 59),
        "last_year": ts(2025, 12, 31, 23, 59, 59),
    }
    for i, when in enumerate(dates.values()):
        amount = 10 ** i
        p = l.policy(0, old, ptype="fulljump")
        l.claim(p, amount, when)
        l.refund(p, amount * 2, when)
        l.referral(amount * 3, when)
    c = pnl(l)["current"]
    expected = {"daily": 1, "weekly": 11, "monthly": 111, "annual": 1111}
    for k, v in expected.items():
        assert c[k]["claims_xanax"] == v
        assert c[k]["refunds_xanax"] == 2 * v
        assert c[k]["referrals_xanax"] == 3 * v
        assert c[k]["net_xanax"] == -6 * v
    prev = pnl(l)["history"]["annual"][1]
    assert prev["claims_xanax"] == 10000


@pytest.mark.parametrize("now,week,month_end", [
    (ts(2027, 1, 1, 0, 0, 0), ("2026-12-28", "2027-01-03"), "2027-01-31"),
    (ts(2027, 1, 3, 23, 59, 59), ("2026-12-28", "2027-01-03"), "2027-01-31"),
    (ts(2027, 1, 4), ("2027-01-04", "2027-01-10"), "2027-01-31"),
    (ts(2028, 2, 29), ("2028-02-28", "2028-03-05"), "2028-02-29"),
])
def test_calendar_ranges_across_years_and_leap_days(ledger, now, week, month_end):
    c = pnl(ledger, now)["current"]
    assert (c["weekly"]["start_date"], c["weekly"]["end_date"]) == week
    assert c["monthly"]["end_date"] == month_end


def test_profit_includes_claims_refunds_and_referrals(ledger):
    l = ledger
    p = l.policy(40)
    l.claim(p, 10, usd=7_000_000)
    q = l.policy(2, ptype="fulljump")
    l.refund(q, 2, usd=1_500_000)
    l.referral(3, kind="commission", usd=2_400_000)
    l.referral(1, kind="welcome")
    l.conn.execute("""INSERT INTO referrals (referring_id, referred_id, code, registered_at)
                      VALUES (?, ?, 'PNL', ?)""", (BASE, BASE + 1, NOW))
    rid = l.conn.execute("SELECT id FROM referrals WHERE referred_id = ?", (BASE + 1,)).fetchone()[0]
    l.conn.execute("""INSERT INTO referral_commissions
                      (referral_id, referring_id, referred_id, policy_id, premium, amount_hundredths, created_at)
                      VALUES (?, ?, ?, ?, 40, 500, ?)""", (rid, BASE, BASE + 1, p[0], NOW))
    d = pnl(l)
    for k in ("daily", "weekly", "monthly", "annual"):
        r = d["current"][k]
        assert (r["premiums_xanax"], r["policies_count"]) == (42, 2)
        assert (r["claims_xanax"], r["claims_count"]) == (10, 1)
        assert (r["refunds_xanax"], r["refunds_count"]) == (2, 1)
        assert (r["referrals_xanax"], r["referrals_count"]) == (4, 2)
        assert r["net_xanax"] == 26
        assert r["premiums_usd"] == 42 * PRICE
        assert r["claims_usd"] == 7_000_000
        assert r["refunds_usd"] == 1_500_000
        assert r["referrals_usd"] == 2_400_000 + PRICE
        assert r["net_usd"] == 42 * PRICE - 7_000_000 - 1_500_000 - 2_400_000 - PRICE
        assert r["margin_pct"] == round(26 / 42 * 100, 2)


def test_loss_and_usd_fallback(ledger):
    l = ledger
    p = l.policy(20, ts(2026, 12, 29))
    l.claim(p, 31, NOW)
    l.claim(p, 0, NOW, usd=0)
    l.referral(2, NOW)
    c = pnl(l)["current"]
    assert c["daily"]["net_xanax"] == -33
    assert c["daily"]["net_usd"] == -33 * PRICE
    assert c["daily"]["margin_pct"] is None
    assert c["weekly"]["net_xanax"] == -13
    assert c["weekly"]["margin_pct"] == -65


def test_exclusions(ledger):
    l = ledger
    t = l.policy(100, test=1, ptype="fulljump")
    l.claim(t, 50)
    l.refund(t, 2)
    tr = l.policy(100, status="rejected", test=1, refund_status="refunded", refunded_at=NOW)
    l.policy(20, status="pending", paid=None)
    l.policy(20, status="unpaid", paid=None)
    l.policy(20, status="pending", paid=NOW)
    l.policy(20, status="unpaid", paid=NOW)
    l.policy(20, status="active", paid=None)
    p = l.policy(20, status="expired", ptype="fulljump")
    l.policy(4, status="replaced")
    for st in ("pending", "needs_review", "rejected", "denied"):
        l.claim(p, 30, status=st)
    l.refund(p, 2, status="eligible")
    q = l.policy(2, ptype="fulljump")
    l.refund(q, 2, status="voided")
    l.referral(5, status="queued")
    l.referral(5, status="void")
    d = pnl(l)
    for k in ("daily", "weekly", "monthly", "annual"):
        r = d["current"][k]
        assert (r["premiums_xanax"], r["policies_count"]) == (26, 3)
        assert (r["claims_xanax"], r["claims_count"]) == (0, 0)
        assert (r["refunds_xanax"], r["refunds_count"]) == (0, 0)
        assert (r["referrals_xanax"], r["referrals_count"]) == (0, 0)
        assert r["net_xanax"] == 26


def test_rejected_policy_refund_counted_once_on_refund_date(ledger):
    l = ledger
    yesterday = ts(2026, 12, 29, 10)
    l.policy(20, yesterday, status="rejected", refund_status="refunded", refunded_at=NOW)
    l.policy(11, NOW, status="rejected")
    l.conn.execute("""INSERT INTO unmatched_payments (event_id, item, qty, event_time, status, created_at, resolved_at)
                      VALUES ('pnl-test-unmatched', 'Xanax', 9, ?, 'refunded', ?, ?)""", (NOW, NOW, NOW))
    d = pnl(l)
    today, yesterday_row = d["history"]["daily"][:2]
    assert yesterday_row["premiums_xanax"] == 20
    assert yesterday_row["refunds_xanax"] == 0
    assert today["premiums_xanax"] == 11
    assert today["refunds_xanax"] == 20
    assert today["rejected_refunds_count"] == 1
    assert today["refunds_usd"] == 20 * PRICE
    assert today["net_xanax"] == -9
    assert d["current"]["weekly"]["net_xanax"] == 11
    assert d["refunds_owed"] == {"count": 1, "xanax": 11}


def test_legacy_paid_rows_without_payment_timestamp(ledger):
    l = ledger
    p = l.policy(10, ptype="fulljump")
    c = l.claim(p, 3)
    r = l.refund(p, 2)
    f = l.referral(1)
    l.conn.execute("UPDATE claims SET paid_at = NULL WHERE id = ?", (c,))
    l.conn.execute("UPDATE policy_refunds SET resolved_at = NULL WHERE id = ?", (r,))
    l.conn.execute("UPDATE referral_rewards SET paid_at = NULL WHERE id = ?", (f,))
    assert pnl(l)["current"]["daily"]["net_xanax"] == 4


def _clear_shared():
    conn = A.db()
    try:
        with conn:
            ids = "SELECT id FROM policies WHERE player_id BETWEEN ? AND ?"
            args = (BASE, BASE + 999)
            conn.execute(f"DELETE FROM policy_refunds WHERE policy_id IN ({ids})", args)
            conn.execute("DELETE FROM claims WHERE player_id BETWEEN ? AND ?", args)
            conn.execute("DELETE FROM referral_rewards WHERE player_id BETWEEN ? AND ?", args)
            conn.execute("DELETE FROM policies WHERE player_id BETWEEN ? AND ?", args)
    finally:
        conn.close()


@pytest.fixture()
def shared_ledger():
    _clear_shared()
    conn = A.db()
    try:
        yield Ledger(conn)
    finally:
        conn.rollback()
        conn.close()
        _clear_shared()


def test_owner_endpoint_reflects_new_payments(client, owner_headers, shared_ledger):
    before = client.get("/api/admin/pnl", headers=owner_headers)
    assert before.status_code == 200
    assert before.headers.get("Cache-Control") == "no-store"
    b = before.get_json()["current"]
    now = int(time.time())
    l = shared_ledger
    p = l.policy(20, now)
    claim = l.claim(p, 7, now, status="pending")
    l.conn.commit()
    mid = client.get("/api/admin/pnl", headers=owner_headers).get_json()["current"]
    for k in b:
        assert mid[k]["premiums_xanax"] - b[k]["premiums_xanax"] == 20
        assert mid[k]["claims_xanax"] == b[k]["claims_xanax"]
    ok, msg = A.action_pay_claim(l.conn, claim, now)
    assert ok, msg
    l.conn.commit()
    after = client.get("/api/admin/pnl", headers=owner_headers).get_json()["current"]
    for k in b:
        assert after[k]["claims_xanax"] - b[k]["claims_xanax"] == 7
        assert after[k]["net_xanax"] - b[k]["net_xanax"] == 13


def test_pnl_frontend_markup_and_csp():
    html = src("index.html")
    js = src("static/app.js")
    start = html.index('<div id="od-pnl"')
    end = html.index('<div id="od-sec-policies"', start)
    panel = html[start:end]
    dash = html.index('<section id="owner-dashboard"')
    assert dash < html.index('id="owner-stats"') < start < html.index("</section>", dash)
    assert "Profit &amp; Loss" in panel
    assert re.findall(r'data-pnl-period="([^"]+)"', panel) == ["daily", "weekly", "monthly", "annual"]
    assert not re.search(r"\s(on[a-z]+|style)\s*=", panel, re.I)
    assert "<script" not in panel and "<style" not in panel
    block = js[js.index("    // Owner-only Profit & Loss."):js.index("    // Owner stats panel (t157u):")]
    assert 'addEventListener("click"' in block
    assert '"/api/admin/pnl"' in block
    assert "innerHTML" not in block
    assert not re.search(r"\s(on[a-z]+|style)\s*=", block, re.I)
    load = js[js.index("async function loadDashboard()"):js.index("    // Owner-only Profit & Loss.")]
    assert "loadOwnerPnl()" in load


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_pnl_frontend_renders_and_switches_periods(ledger):
    l = ledger
    p = l.policy(20)
    l.claim(p, 30)
    l.policy(5, ts(2025, 3, 1))
    data = pnl(l)
    js = src("static/app.js")
    block = js[js.index("    // Owner-only Profit & Loss."):js.index("    // Owner stats panel (t157u):")]
    harness = r"""
class E {
  constructor(tag) { this.tag=tag; this.children=[]; this.attrs={}; this.listeners={}; this._text=''; this.className='';
    const self=this; this.classList={toggle(c,on){let s=new Set(self.className.split(' ').filter(Boolean)); on?s.add(c):s.delete(c); self.className=[...s].join(' ');}}; }
  set textContent(v){this._text=String(v);this.children=[];}
  get textContent(){return this._text+this.children.map(c=>c.textContent).join(' ');}
  appendChild(c){this.children.push(c);return c;}
  append(...c){this.children.push(...c);}
  setAttribute(k,v){this.attrs[k]=String(v);}
  getAttribute(k){return this.attrs[k] ?? null;}
  hasAttribute(k){return k in this.attrs;}
  addEventListener(k,f){this.listeners[k]=f;}
}
const ids={};
for (const id of ['od-pnl','od-pnl-tiles','od-pnl-table','od-pnl-status','od-pnl-range','od-pnl-owed']) ids[id]=new E('div');
const buttons=['daily','weekly','monthly','annual'].map(p=>{const b=new E('button');b.setAttribute('data-pnl-period',p);return b;});
const document={getElementById:id=>ids[id]||null,querySelectorAll:()=>buttons,createElement:t=>new E(t),addEventListener(){}};
let adminToken='owner';
const fmtCentral=()=> 'time';
const DATA=INPUT;
async function adminFetch(){return DATA;}
"""
    script = harness.replace("INPUT", json.dumps(data)) + block + r"""
(async()=>{
 await loadOwnerPnl();
 const tiles=ids['od-pnl-tiles'].children.map(t=>({text:t.textContent,net:t.children.find(c=>c.className.startsWith('od-pnl-net')).className}));
 const out={tiles,tables:{}};
 for(const b of buttons){
   b.listeners.click();
   out.tables[b.getAttribute('data-pnl-period')]={
     rows:ids['od-pnl-table'].children[0].children[1].children.length,
     text:ids['od-pnl-table'].textContent,
     pressed:b.getAttribute('aria-pressed')};
 }
 await loadOwnerPnl();
 out.preserved=ids['od-pnl-table'].textContent;
 clearOwnerPnl();
 out.cleared=ids['od-pnl-tiles'].textContent+ids['od-pnl-table'].textContent;
 console.log(JSON.stringify(out));
})().catch(e=>{console.error(e);process.exit(1);});
"""
    out = subprocess.run([shutil.which("node"), "-e", script], capture_output=True, text=True, check=True)
    result = json.loads(out.stdout)
    assert len(result["tiles"]) == 4
    assert "Net Loss" in result["tiles"][0]["text"]
    assert "od-pnl-loss" in result["tiles"][0]["net"]
    assert "Referrals" not in result["tiles"][0]["text"]
    assert {k: v["rows"] for k, v in result["tables"].items()} == {
        "daily": 7, "weekly": 8, "monthly": 12, "annual": 2}
    assert all(v["pressed"] == "true" for v in result["tables"].values())
    assert "2025-01-01 – 2025-12-31" in result["preserved"]
    assert result["cleared"] == ""
