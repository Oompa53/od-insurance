"""t465u regression: the one-time startup fix that records Claim #1 as an Ecstasy overdose (not Xanax).

Each case builds its own SQLite file, like the production volume DB before the deploy, points the app at it, and runs
init_db() the way a restart / deploy does."""
import json
import os
import shutil
import sqlite3
import tempfile
import time

import pytest

from conftest import A

PRICE = 820_000


def _fresh_file():
    d = tempfile.mkdtemp(prefix="od-claim1-")
    return d, os.path.join(d, "c1.db")


def _insert(path, policy_type="fulljump", drug="xanax", payout="xanax", multiplier=1, odx=0, payout_version=2,
            loyalty=0, status="paid", test_mode=0, override=None, custom=None, with_overdose=True, price=PRICE,
            claim_id=1):
    """Insert one paid policy + claim (and a linked overdose row) straight into the DB file."""
    now = int(time.time())
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    base = A.POLICIES[policy_type]["base"]
    cur = conn.execute(
        """INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at, end_time,
               max_claims, claims_used, status, paid_at, duration_hours, test_mode, multiplier, payout_version,
               has_overdose_x, dose_cap, ecstasy_dose_cap)
           VALUES (?, 'ClaimOne', ?, ?, ?, ?, ?, ?, ?, 1, 'expired', ?, ?, ?, ?, ?, ?, 4, 1)""",
        (7654321, policy_type, A.POLICIES[policy_type]["message"], base * multiplier, base * multiplier, now - 400000,
         now - 100000, A.POLICIES[policy_type]["max_claims"], now - 390000, A.POLICIES[policy_type]["hours"], test_mode,
         multiplier, payout_version, odx))
    pol_id = cur.lastrowid
    pol = conn.execute("SELECT * FROM policies WHERE id = ?", (pol_id,)).fetchone()
    xp, xbd = A.calc_payout(conn, pol, "xanax", now - 300000)
    ep, ebd = A.calc_payout(conn, pol, "ecstasy", now - 300000)
    if loyalty:
        for bd in (xbd, ebd):
            bd["loyalty_bonus"] = loyalty
        xp, ep = xp + loyalty, ep + loyalty
        xbd["total"], ebd["total"] = xp, ep
    if payout == "xanax":
        p, bd = xp, xbd
    elif payout == "ecstasy":
        p, bd = ep, ebd
    else:
        p, bd = custom, xbd
    if override is not None:
        p = override
        bd = dict(bd, override=override, total=override)
    conn.execute(
        """INSERT INTO claims (id, policy_id, player_id, event_text, status, created_at, source, drug, od_count, payout,
               payout_json, note, paid_at, xanax_price_usd, usd_value, price_source)
           VALUES (?, ?, 7654321, 'Automatic: overdose #3 detected', ?, ?, 'auto', ?, 3, ?, ?, ?, ?, ?, ?, 'torn_api')""",
        (claim_id, pol_id, status, now - 300000, drug, p, json.dumps(bd),
         "Overdose on xanax during coverage." if drug == "xanax" else None,
         now - 290000 if status == "paid" else None, price if status == "paid" else None,
         (p * price) if (status == "paid" and price) else None))
    if with_overdose:
        conn.execute("""INSERT INTO overdoses (player_id, od_count, window_start, window_end, drug, outcome, claim_id,
                            policy_id, note, detected_at) VALUES (7654321, 3, ?, ?, ?, 'claim_filed', ?, ?, ?, ?)""",
                     (now - 301000, now - 300000, drug, claim_id, pol_id,
                      "Covered by Happy Jump Protection." if drug == "xanax" else None, now - 300000))
        conn.execute("""INSERT INTO forwarded_events (event_id, sender_id, event_time, drug, outcome, claim_id, policy_id,
                            created_at) VALUES ('fwd-claim1', 7654321, ?, ?, 'filed', ?, ?, ?)""",
                     (now - 300000, drug, claim_id, pol_id, now - 300000))
    conn.commit()
    conn.close()
    return {"policy_id": pol_id, "xanax_payout": xp, "ecstasy_payout": ep}


class DB:
    def __init__(self, monkeypatch, preexisting=True, **kw):
        self.d, self.path = _fresh_file()
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(A, "DB_PATH", self.path)
        A.init_db()                      # schema, as on a fresh install
        if preexisting:
            # a production DB from before this fix: rows exist, the one-time flag does not
            self.info = _insert(self.path, **kw)
            conn = sqlite3.connect(self.path)
            conn.execute("DELETE FROM settings WHERE key = ?", (A.CLAIM1_ECSTASY_MIGRATION_KEY,))
            conn.commit()
            conn.close()

    def start(self):
        A.init_db()

    def q(self, sql, *a):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, a).fetchall()]
        finally:
            conn.close()

    def claim(self):
        return self.q("SELECT * FROM claims WHERE id = 1")[0]

    def flag(self):
        r = self.q("SELECT value FROM settings WHERE key = ?", A.CLAIM1_ECSTASY_MIGRATION_KEY)
        return json.loads(r[0]["value"]) if r else None

    def app(self, fn):
        conn = A.db()
        try:
            return fn(conn, int(time.time()))
        finally:
            conn.close()

    def close(self):
        shutil.rmtree(self.d, ignore_errors=True)


@pytest.fixture()
def mk(monkeypatch):
    made = []

    def make(**kw):
        d = DB(monkeypatch, **kw)
        made.append(d)
        return d
    yield make
    for d in made:
        d.close()


def test_preexisting_claim1_xanax_becomes_ecstasy_with_ecstasy_payout(mk):
    d = mk()
    before = d.claim()
    assert before["drug"] == "xanax" and before["payout"] == d.info["xanax_payout"] == 7
    assert d.info["ecstasy_payout"] == 22
    d.start()
    c = d.claim()
    assert c["drug"] == "ecstasy"
    assert c["payout"] == 22 and c["base_payout"] == 22 and c["loyalty_bonus"] == 0
    assert c["usd_value"] == 22 * PRICE and c["xanax_price_usd"] == PRICE
    bd = json.loads(c["payout_json"])
    assert bd["drug"] == "ecstasy" and bd["fulljump_ecstasy"] is True and bd["total"] == 22
    assert "Happy Jump Protection Ecstasy" in bd["formula"] and bd["formula"].endswith("= 22")
    assert "ecstasy" in (c["note"] or "") and "xanax" not in (c["note"] or "")
    od = d.q("SELECT * FROM overdoses WHERE claim_id = 1")
    assert od and all(o["drug"] == "ecstasy" for o in od)
    fw = d.q("SELECT * FROM forwarded_events WHERE claim_id = 1")
    assert fw and all(f["drug"] == "ecstasy" for f in fw)
    flag = d.flag()
    assert flag["changed"] is True and flag["old"]["drug"] == "xanax" and flag["new"]["payout"] == 22


def test_trackers_reflect_ecstasy_and_new_payout(mk):
    d = mk()
    d.start()
    now = int(time.time())
    stats = d.app(lambda conn, n: A.owner_stats(conn, n))
    assert stats["xanax_paid_total"] == 22 and stats["usd_paid_priced"] == 22 * PRICE
    summ = d.app(lambda conn, n: A.summary(conn, n))
    assert summ["xanax_paid_out"] == 22
    led = d.app(lambda conn, n: A.reserve_ledger(conn))
    assert led["paid_out"] == 22 and led["xanax"] == 2 - 22
    uwc = d.app(A.uw_claims)
    assert uwc["totals"]["paid_xanax"] == 22
    prof = d.app(A.uw_profitability)
    assert prof["totals"]["paid_claims"] == 22
    daily = d.app(lambda conn, n: A.daily_summary_data(conn, now + 10 * 86400))
    assert daily["xanax_paid_out"] >= 0
    dash = d.app(lambda conn, n: A.dashboard(conn, n))
    rc = [x for x in dash["recent_claims"] if x["id"] == 1][0]
    assert rc["drug"] == "ecstasy" and rc["payout"] == 22
    assert [o for o in dash["overdoses"] if o["claim_id"] == 1][0]["drug"] == "ecstasy"
    rep = d.app(lambda conn, n: A.build_report(conn, "all_claims", {}, n))
    row = [r for r in rep["rows"] if r["claim_id"] == 1][0]
    assert row["drug"] == "ecstasy" and row["payout"] == 22
    rates = d.app(A.uw_od_rates)
    assert isinstance(rates["by_drug"], list)


def test_daily_summary_counts_updated_payout_when_paid_recently(mk):
    d = mk()
    conn = sqlite3.connect(d.path)
    conn.execute("UPDATE claims SET paid_at = ? WHERE id = 1", (int(time.time()) - 60,))
    conn.commit()
    conn.close()
    d.start()
    daily = d.app(A.daily_summary_data)
    assert daily["xanax_paid_out"] == 22


def test_idempotent_second_start_changes_nothing(mk):
    d = mk()
    d.start()
    snap = (d.q("SELECT * FROM claims"), d.q("SELECT * FROM overdoses"), d.q("SELECT * FROM forwarded_events"), d.flag())
    d.start()
    d.start()
    assert snap == (d.q("SELECT * FROM claims"), d.q("SELECT * FROM overdoses"), d.q("SELECT * FROM forwarded_events"), d.flag())


@pytest.mark.parametrize("kw,expected", [
    (dict(payout="ecstasy"), 22),                 # already corrected by hand to the Ecstasy payout
    (dict(payout="custom", custom=15), 15),       # custom amount
    (dict(override=30), 30),                      # owner payout override
])
def test_already_corrected_or_custom_payout_is_preserved(mk, kw, expected):
    d = mk(**kw)
    d.start()
    c = d.claim()
    assert c["drug"] == "ecstasy"
    assert c["payout"] == expected
    assert c["usd_value"] == expected * PRICE


def test_multiplier_odx_and_loyalty_are_respected(mk):
    d = mk(multiplier=3, odx=1, loyalty=2)
    assert d.info["xanax_payout"] == 9 * 3 + 2 and d.info["ecstasy_payout"] == 26 * 3 + 2
    d.start()
    c = d.claim()
    assert c["drug"] == "ecstasy" and c["payout"] == 80 and c["loyalty_bonus"] == 2 and c["base_payout"] == 78
    assert c["usd_value"] == 80 * PRICE


def test_legacy_payout_version_uses_old_ecstasy_rate(mk):
    d = mk(payout_version=1)
    assert d.info["ecstasy_payout"] == 20
    d.start()
    assert d.claim()["payout"] == 20


def test_pending_claim_payout_updated_without_usd(mk):
    d = mk(status="pending")
    d.start()
    c = d.claim()
    assert c["drug"] == "ecstasy" and c["payout"] == 22 and c["usd_value"] is None


def test_test_mode_claim1_untouched(mk):
    d = mk(test_mode=1)
    before = d.claim()
    d.start()
    after = d.claim()
    for k in ("drug", "payout", "payout_json", "usd_value", "xanax_price_usd", "note", "status"):
        assert after[k] == before[k], k
    assert after["drug"] == "xanax"
    assert d.q("SELECT drug FROM overdoses WHERE claim_id = 1")[0]["drug"] == "xanax"
    assert d.flag()["changed"] is False


def test_claim1_already_ecstasy_untouched(mk):
    d = mk(drug="ecstasy", payout="ecstasy")
    before = d.claim()
    d.start()
    after = d.claim()
    for k in ("drug", "payout", "payout_json", "usd_value", "xanax_price_usd", "note", "status"):
        assert after[k] == before[k], k


def test_fresh_db_then_inserted_xanax_claim1_untouched(mk):
    d = mk(preexisting=False)
    assert d.flag()["skipped"] == "no claim #1 at startup"
    _insert(d.path)
    d.start()
    c = d.claim()
    assert c["drug"] == "xanax" and c["payout"] == 7


def test_other_claims_untouched(mk):
    d = mk()
    conn = sqlite3.connect(d.path)
    conn.execute("""INSERT INTO claims (id, policy_id, player_id, event_text, status, created_at, source, drug, payout)
                    VALUES (2, ?, 7654321, 'x', 'paid', ?, 'auto', 'xanax', 7)""", (d.info["policy_id"], int(time.time())))
    conn.commit()
    conn.close()
    other = d.q("SELECT id, drug, payout, status FROM claims WHERE id = 2")
    d.start()
    assert d.q("SELECT id, drug, payout, status FROM claims WHERE id = 2") == other
    assert d.claim()["drug"] == "ecstasy"


# ---- the exact Torn event the owner shared for Claim #1 (forwarded by JerBearsky [4389958]) ----
HJ_ECSTASY_INNER = ("08:41:15 - 22/12/26 You popped the ecstasy pill into your mouth and downed a glass of water. "
                    "You felt no pleasure, but instead a huge headache, followed by nausea and vomiting. You overdosed.")
HJ_ECSTASY_FORWARD = ('<a href="https://www.torn.com/profiles.php?XID=4389958">JerBearsky</a> sent you an event: '
                      + HJ_ECSTASY_INNER)


def test_exact_claim1_event_parses_as_ecstasy():
    import datetime
    evs = A.parse_overdose_events(HJ_ECSTASY_INNER)
    assert len(evs) == 1 and evs[0]["drug"] == "ecstasy"
    assert A.check_events_format(HJ_ECSTASY_INNER) is None
    assert datetime.datetime.fromtimestamp(evs[0]["od_time"], datetime.timezone.utc).strftime("%H:%M:%S %d/%m/%y") == "08:41:15 22/12/26"
    for raw in (HJ_ECSTASY_FORWARD, "JerBearsky sent you an event: " + HJ_ECSTASY_INNER):
        f = A.parse_forwarded_event(raw)
        assert f is not None and f["drug"] == "ecstasy" and f["overdose"]["drug"] == "ecstasy"
        assert f["sender_name"] == "JerBearsky"
    assert A.parse_forwarded_event(HJ_ECSTASY_FORWARD)["sender_id"] == 4389958


def _make_forwarded(d, fw_drug="xanax", claim_link=True, source="forward+auto"):
    """Turn Claim #1 into a forwarded-event claim carrying the exact Ecstasy event text."""
    conn = sqlite3.connect(d.path)
    od_time = A.parse_tct_timestamp(HJ_ECSTASY_INNER)
    conn.execute("UPDATE claims SET source = ?, event_text = ?, manual_text = ?, od_time = ?, "
                 "note = 'Forwarded claim: overdose on Xanax at 08:41:15 TCT.' WHERE id = 1", (source, HJ_ECSTASY_INNER, HJ_ECSTASY_INNER, od_time))
    conn.execute("UPDATE forwarded_events SET drug = ?, raw_text = ?, od_time = ?, claim_id = ?, outcome = 'merged', "
                 "reason = 'Claim #1 for this overdose was already filed automatically.', sender_id = 7654321 WHERE claim_id = 1",
                 (fw_drug, HJ_ECSTASY_FORWARD, od_time, 1 if claim_link else None))
    conn.commit()
    conn.close()


def test_forwarded_claim1_with_xanax_forward_row_is_corrected(mk):
    d = mk()
    _make_forwarded(d, fw_drug="xanax")
    d.start()
    c = d.claim()
    assert c["drug"] == "ecstasy" and c["payout"] == 22 and c["usd_value"] == 22 * PRICE
    assert c["event_text"] == HJ_ECSTASY_INNER and c["manual_text"] == HJ_ECSTASY_INNER   # original Torn text kept
    assert "Ecstasy" in c["note"] and "Xanax" not in c["note"]
    fw = d.q("SELECT * FROM forwarded_events")
    assert len(fw) == 1 and fw[0]["drug"] == "ecstasy" and fw[0]["raw_text"] == HJ_ECSTASY_FORWARD
    assert d.q("SELECT drug FROM overdoses WHERE claim_id = 1")[0]["drug"] == "ecstasy"
    assert d.flag()["forwarded_events_updated"] == [fw[0]["id"]]


def test_forwarded_event_already_ecstasy_is_left_as_is(mk):
    d = mk()
    _make_forwarded(d, fw_drug="ecstasy")
    before = d.q("SELECT * FROM forwarded_events")
    d.start()
    assert d.q("SELECT * FROM forwarded_events") == before
    assert d.claim()["drug"] == "ecstasy" and d.claim()["payout"] == 22
    assert d.flag()["forwarded_events_updated"] == []


def test_unlinked_forward_row_for_same_sender_and_time_is_corrected(mk):
    d = mk()
    _make_forwarded(d, fw_drug="xanax", claim_link=False)
    d.start()
    assert d.q("SELECT drug FROM forwarded_events")[0]["drug"] == "ecstasy"
    # an unrelated forward (other sender) stays


def test_unrelated_forward_rows_untouched(mk):
    d = mk()
    conn = sqlite3.connect(d.path)
    conn.execute("""INSERT INTO forwarded_events (event_id, sender_id, event_time, drug, outcome, claim_id, created_at)
                    VALUES ('fwd-other', 111, 1, 'xanax', 'filed', 7, 1)""")
    conn.commit()
    conn.close()
    d.start()
    assert d.q("SELECT drug FROM forwarded_events WHERE event_id = 'fwd-other'")[0]["drug"] == "xanax"
    assert d.q("SELECT drug FROM forwarded_events WHERE event_id = 'fwd-claim1'")[0]["drug"] == "ecstasy"


def test_overdose_row_with_unknown_drug_linked_to_claim1_becomes_ecstasy(mk):
    d = mk()
    conn = sqlite3.connect(d.path)
    conn.execute("UPDATE overdoses SET drug = NULL WHERE claim_id = 1")
    conn.commit()
    conn.close()
    d.start()
    assert d.q("SELECT drug FROM overdoses WHERE claim_id = 1")[0]["drug"] == "ecstasy"
