"""Claim Bot paste with no key, no player ID and no policy ID (the form no longer asks for an ID).
A paste is tied to a policy only when auto-detection recorded an overdose for that policy's holder around the pasted
time and exactly one policy matches; otherwise it is stored for owner review. No timestamp: rejected."""
import time

from conftest import A, sent
from helpers import make_policy, od_event

NOW = int(time.time())


def _detect(player, policy_id, t0, t1, drug="xanax", count=1):
    conn = A.db()
    with conn:
        conn.execute("""INSERT OR IGNORE INTO overdoses (player_id, od_count, window_start, window_end, drug, outcome, policy_id, detected_at)
                        VALUES (?, ?, ?, ?, ?, 'claim_filed', ?, ?)""", (player, count, t0, t1, drug, policy_id, t1))
    conn.close()


def _reviews():
    conn = A.db()
    rows = [dict(r) for r in conn.execute("SELECT * FROM forwarded_events WHERE event_id LIKE 'claimbot-paste-%' ORDER BY id")]
    conn.close()
    return rows


def _claims(policy_id):
    conn = A.db()
    rows = [dict(r) for r in conn.execute("SELECT * FROM claims WHERE policy_id = ? ORDER BY id", (policy_id,))]
    conn.close()
    return rows


def _used(policy_id):
    conn = A.db()
    n = conn.execute("SELECT claims_used FROM policies WHERE id = ?", (policy_id,)).fetchone()[0]
    conn.close()
    return n


def anon(client, text):
    return client.post("/api/claim/manual", json={"event_text": text})


def test_unique_detected_overdose_files_on_that_policy(client):
    t = NOW - 1800
    pol = make_policy(7930001, paid_ago=7200)
    _detect(7930001, pol, t - 120, t + 120)
    r = anon(client, od_event(t))
    assert r.status_code == 200 and r.get_json()["success"], r.get_json()
    cs = _claims(pol)
    assert len(cs) == 1 and cs[0]["player_id"] == 7930001 and cs[0]["status"] in ("pending", "needs_review")
    assert not [x for x in _reviews() if x["od_time"] == t]


def test_two_candidates_go_to_review_without_burning_a_slot(client, placeholder_webhook):
    t = NOW - 5400
    a = make_policy(7930002, paid_ago=7200)
    b = make_policy(7930003, paid_ago=7200)
    _detect(7930002, a, t - 60, t + 60)
    _detect(7930003, b, t - 60, t + 60)
    sent()
    r = anon(client, od_event(t))
    assert r.status_code == 200 and r.get_json().get("needs_review") is True, r.get_json()
    assert r.get_json()["message"] == "Your overdose event was received and is waiting for review."
    assert _claims(a) == [] and _claims(b) == [] and _used(a) == 0 and _used(b) == 0
    mine = [x for x in _reviews() if x["od_time"] == t]
    assert len(mine) == 1 and mine[0]["outcome"] == "needs_review" and "2 policies" in mine[0]["reason"]
    assert "#%d" % a in mine[0]["reason"] and "#%d" % b in mine[0]["reason"]
    assert od_event(t)[:60] in mine[0]["raw_text"]
    assert any("needs_review" in p for p in sent())
    # the same paste again is not stored twice
    r2 = anon(client, od_event(t))
    assert r2.status_code == 200 and r2.get_json().get("already_filed") is True
    assert len([x for x in _reviews() if x["od_time"] == t]) == 1


def test_no_detected_overdose_goes_to_review(client):
    t = NOW - 9000
    pol = make_policy(7930004, paid_ago=7200)     # covers t, but no detected overdose for its holder
    r = anon(client, od_event(t))
    assert r.status_code == 200 and r.get_json().get("needs_review") is True, r.get_json()
    assert _claims(pol) == [] and _used(pol) == 0
    assert len([x for x in _reviews() if x["od_time"] == t]) == 1


def test_detected_overdose_of_another_drug_is_not_matched(client):
    t = NOW - 12600
    pol = make_policy(7930005, paid_ago=7200)
    _detect(7930005, pol, t - 60, t + 60, drug="ecstasy")
    r = anon(client, od_event(t))                  # a Xanax overdose
    assert r.status_code == 200 and r.get_json().get("needs_review") is True
    assert _claims(pol) == []


def test_no_timestamp_is_rejected(client):
    before = len(_reviews())
    r = anon(client, "You took some Xanax and downed a glass of water. A headache was followed by nausea and vomiting. You overdosed.")
    assert r.status_code == 400 and "No time was found" in r.get_json()["error"], r.get_json()
    assert "ID" not in r.get_json()["error"]
    assert len(_reviews()) == before


def test_not_an_overdose_or_empty_is_rejected(client):
    assert anon(client, "hello there").status_code == 400
    assert client.post("/api/claim/manual", json={"event_text": ""}).status_code == 400


def test_player_id_api_still_works(client):
    t = NOW - 1500
    pol = make_policy(7930006, paid_ago=7200)
    r = client.post("/api/claim/manual", json={"player_id": 7930006, "event_text": od_event(t)})
    assert r.status_code == 200, r.get_json()
    assert len(_claims(pol)) == 1
    r = client.post("/api/claim/manual", json={"player_id": "abc", "event_text": od_event(t)})
    assert r.status_code == 400


def test_form_has_no_id_boxes_and_no_id_messages():
    from conftest import ROOT
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="claim-player-id"' not in html and 'id="claim-policy-id"' not in html and 'id="claim-keyless"' not in html
    assert "claim-player-id" not in js and "claim-policy-id" not in js
    assert html.count("Backup if you did not forward your event: paste your overdose event.</p>") == 2
    seg = html[html.index('id="claim-bot"'):html.index("</section>", html.index('id="claim-bot"'))]
    assert "player ID" not in seg and "policy ID" not in seg
    assert 'id="claim-log"' in seg and 'id="submit-claim"' in seg
    sub = js[js.index('document.getElementById("submit-claim").addEventListener'):]
    sub = sub[:sub.index("loadHistory();")]
    assert "player ID" not in sub and "policy ID" not in sub
