"""t345u/t347u/t348u: simple customer page, payment-only policies, open testimonials and the moderation rules.

Moderation flow under test: every submission is saved as 'pending'; only the owner's approve action makes it public;
GET /api/testimonials and the page show approved entries only; rejected/deleted never show; re-submitting creates a new
pending entry and never changes an approved one; nothing about a testimonial is posted to Discord except the owner's
private daily count."""
import os
import sqlite3
import time

import pytest

from conftest import A, ROOT, TMP, sent
from helpers import make_policy

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "od-body.css").read_text(encoding="utf-8")


def _set(key, value):
    conn = A.db()
    with conn:
        if value is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            A._set_setting(conn, key, value)
    conn.close()


def _wipe_testimonials():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM testimonials")
        conn.execute("DELETE FROM testimonial_ip_hits")
    conn.close()


@pytest.fixture(autouse=True)
def _simple():
    _set("simple_mode", None)          # default = on
    _wipe_testimonials()
    yield
    _set("simple_mode", None)
    _wipe_testimonials()


def post(client, text="Paid fast after my overdose, thank you!", name=None, website=None, ip="10.0.0.1", **extra):
    body = {"text": text, "consent": True}   # t440u: consent is required
    if name is not None:
        body["name"] = name
    if website is not None:
        body["website"] = website
    body.update(extra)
    return client.post("/api/testimonials/submit", json=body, environ_base={"REMOTE_ADDR": ip})


def public(client):
    return client.get("/api/testimonials").get_json()["testimonials"]


def admin_items(client, headers, status="all"):
    return client.get("/api/admin/testimonials?status=" + status, headers=headers).get_json()["items"]


def act(client, headers, tid, action):
    return client.post("/api/admin/testimonials/%d/%s" % (tid, action), headers=headers)


# ---- simple_mode setting ------------------------------------------------------------------------------------------

def test_simple_mode_default_on_and_owner_can_turn_it_off(client):
    js = client.get("/config.js").get_data(as_text=True)
    assert '"simpleMode": true' in js and 'classList.add("od-simple")' in js
    _set("simple_mode", "0")
    js = client.get("/config.js").get_data(as_text=True)
    assert '"simpleMode": false' in js and "od-simple" not in js
    conn = A.db()
    with conn:
        assert A.set_daily_setting(conn, "simple_mode", "on")[0]
    assert A.daily_setting(conn, "simple_mode") is True
    conn.close()


def test_setting_via_dashboard_api(client, owner_headers):
    r = client.get("/api/admin/daily", headers=owner_headers)
    if r.status_code == 404:
        pytest.skip("no daily settings route")
    assert "simple_mode" in r.get_data(as_text=True)


# ---- open testimonials --------------------------------------------------------------------------------------------

def test_open_submission_is_pending_unverified_and_not_public(client, owner_headers):
    r = post(client, name="Happy Buyer")
    assert r.status_code == 200 and r.get_json()["message"] == A.TESTIMONIAL_THANKS
    items = admin_items(client, owner_headers, "pending")
    assert len(items) == 1
    t = items[0]
    assert t["status"] == "pending" and t["verified"] is False and t["player_id"] is None and t["player_name"] == "Happy Buyer"
    assert public(client) == []
    assert "Paid fast" not in client.get("/").get_data(as_text=True)


def test_no_key_or_player_id_needed_and_key_is_ignored(client, owner_headers):
    assert post(client, api_key="P7900001SECRETKY", player_id=7900001).status_code == 200
    t = admin_items(client, owner_headers)[0]
    assert t["verified"] is False and t["player_id"] is None and t["status"] == "pending"


def test_name_rules(client, owner_headers):
    assert post(client, name="x" * 41).status_code == 400
    assert post(client, name="see www.example.com").status_code == 400
    assert post(client, name="http://x.y", ip="10.0.0.2").status_code == 400
    assert post(client, name="   ", ip="10.0.0.3").status_code == 200
    t = admin_items(client, owner_headers)[0]
    assert t["player_name"] is None and t["show_name"] is False


def test_text_rules_still_apply(client):
    for i, bad in enumerate(("short", "x" * 701, "see https://example.com now", 12345)):
        assert post(client, text=bad, ip="10.1.0.%d" % i).status_code == 400


def test_honeypot_stores_nothing(client, owner_headers):
    r = post(client, website="http://spam.example")
    assert r.status_code == 200                 # looks normal to a bot
    assert admin_items(client, owner_headers) == []


def test_per_ip_daily_limit_and_no_raw_ip_stored(client):
    codes = [post(client, text="Great insurance number %d!" % i, ip="10.9.9.9").status_code for i in range(4)]
    assert codes == [200, 200, 200, 429]
    assert post(client, text="Another person, other IP.", ip="10.9.9.8").status_code == 200
    conn = A.db()
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    rows = [tuple(r) for r in conn.execute("SELECT * FROM testimonial_ip_hits")]
    conn.close()
    assert rows and not any("10.9.9.9" in str(r) for r in rows)


def test_pending_cap(client, monkeypatch):
    monkeypatch.setattr(A, "TESTIMONIAL_PENDING_CAP", 3)
    for i in range(3):
        assert post(client, text="Pending number %d here." % i, ip="10.2.0.%d" % i).status_code == 200
    r = post(client, text="One more than the cap.", ip="10.2.1.1")
    assert r.status_code == 503 and r.get_json()["error"] == A.TESTIMONIAL_FULL


# ---- moderation (t348u) -------------------------------------------------------------------------------------------

def test_moderation_flow_only_approved_is_public(client, owner_headers):
    post(client, text="First one, with a name.", name="Ann", ip="10.3.0.1")
    post(client, text="Second one, no name given.", ip="10.3.0.2")
    post(client, text="Third one, will be rejected.", ip="10.3.0.3")
    ids = {t["text"]: t["id"] for t in admin_items(client, owner_headers)}
    assert public(client) == []
    assert act(client, owner_headers, ids["First one, with a name."], "approve").status_code == 200
    assert act(client, owner_headers, ids["Second one, no name given."], "approve").status_code == 200
    assert act(client, owner_headers, ids["Third one, will be rejected."], "reject").status_code == 200
    shown = {t["text"]: t for t in public(client)}
    assert set(shown) == {"First one, with a name.", "Second one, no name given."}
    assert shown["First one, with a name."]["name"] == "Ann" and shown["First one, with a name."]["verified"] is False
    assert shown["Second one, no name given."]["name"] is None and shown["Second one, no name given."]["verified"] is False
    assert all("player_id" not in t for t in public(client))
    # rejected never shows; deleting an approved one removes it
    assert act(client, owner_headers, ids["First one, with a name."], "delete").status_code == 200
    assert [t["text"] for t in public(client)] == ["Second one, no name given."]
    # un-approving (reject) hides it again
    assert act(client, owner_headers, ids["Second one, no name given."], "reject").status_code == 200
    assert public(client) == []


def test_public_list_filters_on_status_whatever_else_is_in_the_table():
    now = int(time.time())
    conn = A.db()
    with conn:
        for st in ("pending", "rejected", "PENDING", "approved ", "", "deleted"):
            conn.execute("INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at, verified) "
                         "VALUES (NULL, 'X', 1, ?, ?, ?, 0)", ("status " + repr(st), st, now))
        conn.execute("INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at, verified) "
                     "VALUES (NULL, 'X', 1, 'the approved one', 'approved', ?, 0)", (now,))
    rows = A.public_testimonials(conn)
    conn.close()
    assert [r["text"] for r in rows] == ["the approved one"]


def test_resubmitting_never_bypasses_review(client, owner_headers):
    post(client, text="Same words, sent again.", ip="10.4.0.1")
    tid = admin_items(client, owner_headers)[0]["id"]
    act(client, owner_headers, tid, "approve")
    # the same text again, and a submission that tries to set status / id / verified, are new pending rows
    assert post(client, text="Same words, sent again.", ip="10.4.0.2").status_code == 200
    assert post(client, text="Trying to approve myself.", ip="10.4.0.3", status="approved", id=tid, verified=True,
                approve=True, show_name=True).status_code == 200
    items = admin_items(client, owner_headers)
    assert len(items) == 3
    assert [t["status"] for t in items if t["id"] != tid] == ["pending", "pending"]
    assert all(t["verified"] is False for t in items)
    assert [t["text"] for t in public(client)] == ["Same words, sent again."]
    assert len(public(client)) == 1


def test_rejected_resubmission_stays_hidden(client, owner_headers):
    post(client, text="I will be rejected once.", ip="10.5.0.1")
    tid = admin_items(client, owner_headers)[0]["id"]
    act(client, owner_headers, tid, "reject")
    post(client, text="I will be rejected once.", ip="10.5.0.2")
    assert public(client) == []
    assert sorted(t["status"] for t in admin_items(client, owner_headers)) == ["pending", "rejected"]


def test_no_public_or_customer_route_can_change_status(client):
    post(client, text="Nobody but the owner can approve.", ip="10.6.0.1")
    conn = A.db()
    tid = conn.execute("SELECT id FROM testimonials").fetchone()[0]
    conn.close()
    for path in ("/api/admin/testimonials/%d/approve" % tid, "/api/admin/testimonials"):
        assert client.post(path, json={"action": "approve", "id": tid}).status_code in (401, 403)
    for m in ("put", "patch", "delete"):
        assert getattr(client, m)("/api/testimonials/%d" % tid, json={"status": "approved"}).status_code in (404, 405)
        assert getattr(client, m)("/api/testimonials/submit", json={"status": "approved"}).status_code in (404, 405)
    assert public(client) == []
    # the only routes touching testimonials: public GET list, public POST submit, owner admin routes
    rules = {(r.rule, tuple(sorted(r.methods - {"HEAD", "OPTIONS"}))) for r in A.app.url_map.iter_rules() if "testimonial" in r.rule}
    assert rules == {("/api/testimonials", ("GET",)), ("/api/testimonials/submit", ("POST",)),
                     ("/api/admin/testimonials", ("GET", "POST")), ("/api/admin/testimonials/<int:tid>/<action>", ("POST",))}


def test_no_setting_skips_review():
    names = list(A.DAILY_SETTINGS) + [n for n in dir(A) if n.isupper()]
    assert not [n for n in names if "testimonial" in n.lower() and ("auto" in n.lower() or "approve" in n.lower() or "skip" in n.lower())]
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    seg = src[src.index("def init_testimonial_schema"):src.index("def cli_testimonials")]
    # 'approved' is written in exactly one place: the owner's approve action
    assert seg.count('"approve": "approved"') == 1
    assert "'approved'" not in seg.replace("WHERE status = 'approved'", "")


def test_nothing_published_to_discord(client, owner_headers, placeholder_webhook):
    sent()
    post(client, text="Secret words for the owner only.", name="Bob", ip="10.7.0.1")
    tid = admin_items(client, owner_headers)[0]["id"]
    act(client, owner_headers, tid, "approve")
    post(client, text="Another pending one, private.", ip="10.7.0.2")
    posts = sent()
    assert not any("Secret words" in p or "Another pending" in p for p in posts)
    conn = A.db()
    txt = A.daily_summary_text(conn)
    conn.close()
    assert "Testimonials waiting for review: 1 (private count for the owner; review them in the dashboard)" in txt
    assert "Another pending" not in txt and "Secret words" not in txt


def test_page_shows_only_what_the_api_returns():
    seg = JS[JS.index("async function loadTestimonials("):JS.index("function updateTestimonialForm(")]
    assert "/api/testimonials" in seg and "/api/admin" not in seg
    assert '"Customer"' in seg and 'sec.classList.add("hidden")' in seg


def test_full_mode_still_requires_key(client):
    _set("simple_mode", "0")
    assert client.post("/api/testimonials/submit", json={"text": "Great service, recommended."}).status_code == 401


# ---- schema upgrade -----------------------------------------------------------------------------------------------

def test_old_testimonials_table_is_upgraded(tmp_path):
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE testimonials (id INTEGER PRIMARY KEY AUTOINCREMENT, player_id INTEGER NOT NULL, player_name TEXT,
            show_name INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at INTEGER NOT NULL, reviewed_at INTEGER);
        CREATE UNIQUE INDEX ux_testimonial_pending ON testimonials(player_id) WHERE status = 'pending';
        INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at) VALUES (1, 'Old', 1, 'Old approved text', 'approved', 1);
        INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at) VALUES (2, 'Old2', 0, 'Old pending text', 'pending', 2);
    """)
    A.init_testimonial_schema(c)
    A.init_testimonial_schema(c)     # idempotent
    rows = [dict(r) for r in c.execute("SELECT * FROM testimonials ORDER BY id")]
    assert [(r["player_id"], r["status"], r["verified"]) for r in rows] == [(1, "approved", 1), (2, "pending", 1)]
    c.execute("INSERT INTO testimonials (player_id, text, status, created_at, verified) VALUES (NULL, 'new', 'pending', 3, 0)")
    c.execute("INSERT INTO testimonials (player_id, text, status, created_at, verified) VALUES (NULL, 'new2', 'pending', 4, 0)")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO testimonials (player_id, text, status, created_at) VALUES (2, 'dup', 'pending', 5)")
    c.close()


# ---- payment-only policies ----------------------------------------------------------------------------------------

def _pay(eid, pid, qty, msg, ts):
    return {eid: {"timestamp": ts, "event": 'You were sent %dx Xanax from <a href="profiles.php?XID=%d">Buyer%d</a> with the message: %s'
                  % (qty, pid, pid, msg)}}


def test_payment_creates_and_activates_policy_in_simple_mode():
    cfg = A.POLICIES["weekprot"]
    price = [p for _, p in A.premium_options(cfg)][0]
    now = int(time.time())
    ts = now - A.EVENT_SLACK - 30
    conn = A.db()
    with conn:
        A._set_setting(conn, "unmatched_since", "0")
        act_ids = A.process_events(conn, _pay("t345-pay-1", 7911001, price, cfg["message"], ts), now)
    row = conn.execute("SELECT * FROM policies WHERE player_id = 7911001").fetchone()
    assert row is not None and row["id"] in act_ids and row["status"] == "active" and row["paid_at"] == ts
    assert row["policy_type"] == "weekprot" and row["premium"] == price and row["has_overdose_x"] == 0
    assert conn.execute("SELECT COUNT(*) FROM unmatched_payments WHERE event_id = 't345-pay-1'").fetchone()[0] == 0
    # wrong amount stays unmatched for the owner
    with conn:
        A.process_events(conn, _pay("t345-pay-2", 7911002, price + 1, cfg["message"], ts), now)
    assert conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = 7911002").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM unmatched_payments WHERE event_id = 't345-pay-2'").fetchone()[0] == 1
    conn.close()


def test_payment_waits_for_registration_window_and_full_mode_unchanged():
    cfg = A.POLICIES["weekprot"]
    price = [p for _, p in A.premium_options(cfg)][0]
    now = int(time.time())
    conn = A.db()
    with conn:
        # t377u: simple mode ON -> a fresh matching payment auto-creates on the next poll (no 10-minute wait)
        act = A.process_events(conn, _pay("t345-pay-3", 7911003, price, cfg["message"], now - 10), now)
    row = conn.execute("SELECT * FROM policies WHERE player_id = 7911003").fetchone()
    assert row is not None and row["id"] in act and row["status"] == "active"
    with conn:
        A._set_setting(conn, "simple_mode", "0")
        A.process_events(conn, _pay("t345-pay-4", 7911004, price, cfg["message"], now - A.EVENT_SLACK - 30), now)
    assert conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = 7911004").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM unmatched_payments WHERE event_id = 't345-pay-4'").fetchone()[0] == 1
    conn.close()


# ---- page markup --------------------------------------------------------------------------------------------------

def test_markup_simple_page():
    for sel in ("header .od-keyrow", "#privacy-note", "#player-id-row", "#customer-status", "#policy-history-section",
                "#referrals", "#claimbot-api-box", "#claim-policy", "#odx-declare", 'a[href="#referrals"]'):
        assert sel in CSS, sel
    assert "html:not(.od-simple) .od-simple-only" in CSS and ".od-hp" in CSS
    _st = HTML.index('id="share-testimonial"')
    seg = HTML[_st:HTML.index('</section>', _st)]   # t393u: the section itself (it now sits at the top of the page)
    assert 'data-submit="submitTestimonialOpen"' in seg and "Name (optional)" in seg and 'maxlength="40"' in seg
    assert 'class="od-hp"' in seg and 'name="website"' in seg
    # t440u: the attribution choices name "player ID" as display wording; the form still asks for no key or player ID.
    labels = ("Public: Display my Torn username and player ID.", "Limited: Display my Torn username only.",
              "Anonymous: Display as a verified customer without identifying me.")
    stripped = seg
    for label in labels:
        assert label in seg
        stripped = stripped.replace(label, "")
    assert "api" not in stripped.lower().replace("aria", "") and "player id" not in stripped.lower()
    assert 'api-key' not in seg and 'player-id' not in seg and 'player_id' not in seg
    assert "reviewed by OompaX before it appears" in seg
    assert 'id="owner-entry" href="?owner=1"' in HTML
    assert 'get("owner") === "1"' in JS and "function simplePayHtml(" in JS
    assert " style=" not in seg and "onclick" not in HTML.lower() and "onsubmit" not in HTML.lower()


def test_how_it_works_three_steps():
    """How it works: 'Confirm coverage and train' stays removed; the payout step no longer says 'with or without an API key'."""
    import re
    sec = HTML[HTML.index('id="how-it-works"'):]
    sec = sec[:sec.index("</section>")]
    assert "Confirm coverage and train" not in sec and "Once your payment is received" not in sec
    nums = re.findall(r'font-bold text-white">(\d)</div>', sec)
    assert nums == ["1", "2"], nums
    assert "file claims on your behalf. If a claim doesn't appear" in sec
    assert "with or without an API key" not in sec


def test_how_it_works_simple_page_two_steps():
    """How it works, both views (t366u): step 1 'Purchase Insurance Directly Through Torn' with the linked OompaX, and the
    payout step as step 2. The old full-page steps and the duplicate full-page payout step are removed."""
    sec = HTML[HTML.index('id="how-it-works"'):]
    sec = sec[:sec.index("</section>")]
    assert 'id="how-simple-2"' not in sec and "Send Xanax with the payment message" not in sec
    assert "Choose your policy</h3>" not in sec and "Pick a policy and coverage amount above." not in sec
    assert 'id="how-payout-full"' not in sec and "od-full-only" not in sec
    assert "Enter your Torn player ID</h3>" not in sec and "Choose and purchase your coverage</h3>" not in sec
    assert '<div class="flex gap-4" id="how-simple-1">' in sec and '<div class="flex gap-4" id="how-simple-payout">' in sec
    s1 = sec[sec.index('id="how-simple-1"'):sec.index('id="how-simple-payout"')]
    assert 'text-white">1</div>' in s1
    assert '<h3 class="font-semibold text-sky-300">Purchase Insurance Directly Through Torn</h3>' in s1
    body = ('Send <a href="https://www.torn.com/profiles.php?XID=4504627" target="_blank" rel="noopener noreferrer" '
            'class="text-sky-400 underline">OompaX</a> the required Xanax with the payment message for your chosen policy. '
            "Coverage starts immediately upon receipt of your Xanax!")
    assert body in s1
    assert " style=" not in s1 and "onclick" not in s1
    s2 = sec[sec.index('id="how-simple-payout"'):]
    assert 'text-white">2</div>' in s2 and s2.count("Receive your payout if you overdose") == 1


def test_owner_full_page_wording_matches_customer_page():
    """t366u: the customer-page Key Rules / Overdose X / Loyalty wording shows on both views."""
    for s in ('<li id="rule-simple-pay">', '<li id="rule-simple-unmatched">', 'id="loyalty-simple-note"', 'id="odx-simple-note"'):
        assert s in HTML, s
    assert 'class="od-simple-only" id="rule-simple-pay"' not in HTML
    assert "#optional-odx > div > p:not(#odx-simple-note) { display: none !important; }" in CSS
    # the customer page must show the same ODX note (the old :not(.od-simple-only) selector hid it)
    assert "html.od-simple #optional-odx > div > p:not(#odx-simple-note)" in CSS
    assert "#optional-odx > div > p:not(.od-simple-only)" not in CSS
    assert "#rule-api-key-odx, #unmatched-payments-rules li:first-child," in CSS


def test_underwritten_by_line_is_a_link():
    """Header 'Underwritten by: OompaX [4504627]' with the name linked to the OompaX profile; shown in both views (static markup)."""
    line = ('<p class="text-lg mt-2 text-slate-300">Underwritten by: <a href="https://www.torn.com/profiles.php?XID=4504627" '
            'target="_blank" rel="noopener noreferrer" class="text-sky-400 underline">OompaX [4504627]</a></p>')
    assert HTML.count(line) == 1
    header = HTML[HTML.index("<header"):HTML.index("</header>")]
    assert line in header and "od-simple-only" not in line
    assert ".text-sky-400" in (ROOT / "static" / "tailwind.css").read_text(encoding="utf-8")


def test_claim_bot_intro_without_key_holders_sentence():
    assert "Key holders can also file here" not in HTML and "Key holders can also file here" not in JS
    assert "The Claim Bot below is the backup. Paste your time-stamped overdose event log below" in HTML


def test_privacy_block_removed_everywhere():
    """The 'Your Privacy Matters' block is removed from the page and from the header copy built by app.js."""
    for s in (HTML, JS):
        assert "Your Privacy Matters" not in s and "privacy-note" not in s
        assert "Your training. Your finances. Your business." not in s
        assert "uses API information solely" not in s


def test_owner_link_opens_only_the_sign_in_modal():
    """Owner link / ?owner=1 keep the simple page and open the owner sign-in modal; the full view needs a verified owner key."""
    assert 'id="owner-entry" href="?owner=1" rel="nofollow" data-click="openOwnerModal" data-prevent>Owner</a>' in HTML
    assert 'classList.remove("od-simple")' not in JS.split("function odSimple")[0]      # no early reveal on load
    assert 'get("owner") === "1" && odSimple()) openOwnerModal()' in JS
    m = HTML[HTML.index('id="owner-modal"'):HTML.index('static/app.js"></script>')]
    assert 'class="hidden fixed' in m and 'role="dialog"' in m
    assert "Owner sign-in" in m and "Owner API Key" in m and 'id="owner-modal-key" type="password"' in m
    assert 'data-submit="submitOwnerModal"' in m and ">Sign in</button>" in m and 'data-click="closeOwnerModal"' in m and ">Cancel</button>" in m
    assert "onclick" not in m and "style=" not in m
    fn = JS[JS.index("async function submitOwnerModal()"):JS.index("function openOwnerModal") if JS.index("function openOwnerModal") > JS.index("async function submitOwnerModal()") else len(JS)]
    assert "/api/admin/login" in fn and "localStorage" not in fn and "sessionStorage" not in fn
    # t372u: owner sign-in keeps html.od-simple on (customer view + Owner Dashboard); only toggling simple_mode OFF in Settings removes it
    assert 'classList.remove("od-simple")' not in fn
    assert fn.index("!data.success") < fn.index('getElementById("owner-dashboard").classList.remove("hidden")')
    assert 'classList.toggle("od-simple", !!r.d.settings.simple_mode)' in JS
    assert '(typeof odSimple === "function" && odSimple()) ? simplePayHtml(p, mult)' in JS
    assert 'const oc = document.getElementById("owner-controls"); if (oc) oc.classList.add("hidden");' in JS


# ---- Happy Jump payment message: "OD Happy Jump", old "OD FULL" still accepted -------------------------------------

def test_happy_jump_message_is_od_happy_jump():
    assert A.POLICIES["fulljump"]["message"] == "OD Happy Jump"
    assert 'id: "fulljump"' in JS and 'covers: "4 Xanax + final Ecstasy", message: "OD Happy Jump",' in JS
    assert 'message: "OD FULL"' not in JS
    assert A.MESSAGE_TO_TYPE.get("OD HAPPY JUMP") == "fulljump" and A.MESSAGE_TO_TYPE.get("OD FULL") == "fulljump"
    # other policy messages unchanged
    assert A.POLICIES["xanax1"]["message"] == "OD XANAX1" and 'message: "OD XANAX1"' in JS
    for msg, ptype in (("OD XANAX1", "xanax1"), ("OD WEEK", "weekprot"), ("OD MONTHLY", "monthly"), ("OD STACKCAT", "stackcat")):
        assert A.MESSAGE_TO_TYPE.get(msg) == ptype


@pytest.mark.parametrize("n, msg", list(enumerate(["OD Happy Jump", "OD HAPPY JUMP", "od happy jump", "OD FULL", "od full"])))
def test_happy_jump_payment_auto_creates_with_new_and_old_message(n, msg):
    price = [p for _, p in A.premium_options(A.POLICIES["fulljump"])][0]
    pid = 7912000 + n   # fixed ids: hash() is randomised per process and could collide
    now = int(time.time())
    ts = now - A.EVENT_SLACK - 30
    conn = A.db()
    with conn:
        A._set_setting(conn, "simple_mode", "1")
        A._set_setting(conn, "unmatched_since", "0")
        eid = "hj-auto-%d" % pid
        act = A.process_events(conn, _pay(eid, pid, price, msg, ts), now)
    row = conn.execute("SELECT * FROM policies WHERE player_id = ?", (pid,)).fetchone()
    assert row is not None and row["id"] in act and row["policy_type"] == "fulljump" and row["status"] == "active", msg
    assert row["message"] == "OD Happy Jump"
    assert conn.execute("SELECT COUNT(*) FROM unmatched_payments WHERE event_id = ?", (eid,)).fetchone()[0] == 0
    conn.close()


def _pending(pid, ptype, created):
    cfg = A.POLICIES[ptype]
    price = [p for _, p in A.premium_options(cfg)][0]
    conn = A.db()
    with conn:
        cur = conn.execute("""INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at,
                              end_time, max_claims, status, duration_hours) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 'pending', ?)""",
                           (pid, "P%d" % pid, ptype, cfg["message"], price, price, created, cfg["max_claims"], cfg["hours"]))
    rid = cur.lastrowid
    conn.close()
    return rid, price


@pytest.mark.parametrize("msg", ["OD Happy Jump", "OD FULL"])
def test_happy_jump_pending_policy_matches_new_and_old_message(msg):
    pid = 7913100 + (1 if msg == "OD FULL" else 0)
    now = int(time.time())
    rid, price = _pending(pid, "fulljump", now - 1000)
    conn = A.db()
    with conn:
        A._set_setting(conn, "unmatched_since", "0")
        act = A.process_events(conn, _pay("hj-pend-%d" % pid, pid, price, msg, now - 900), now)
    row = conn.execute("SELECT * FROM policies WHERE id = ?", (rid,)).fetchone()
    assert rid in act and row["status"] == "active" and row["paid_at"] is not None, msg
    assert conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = ?", (pid,)).fetchone()[0] == 1
    conn.close()


def test_happy_jump_wrong_message_or_amount_still_not_matched():
    now = int(time.time())
    ts = now - A.EVENT_SLACK - 30
    price = [p for _, p in A.premium_options(A.POLICIES["fulljump"])][0]
    conn = A.db()
    with conn:
        A._set_setting(conn, "simple_mode", "1")
        A._set_setting(conn, "unmatched_since", "0")
        A.process_events(conn, _pay("hj-bad-1", 7913201, price, "OD HAPPY", ts), now)
        A.process_events(conn, _pay("hj-bad-2", 7913202, price, "OD FULLJUMP", ts), now)
        A.process_events(conn, _pay("hj-bad-3", 7913203, price + 1, "OD Happy Jump", ts), now)
        A.process_events(conn, _pay("hj-bad-4", 7913204, price + 1, "OD FULL", ts), now)
    for pid in (7913201, 7913202, 7913203, 7913204):
        assert conn.execute("SELECT COUNT(*) FROM policies WHERE player_id = ?", (pid,)).fetchone()[0] == 0, pid
    conn.close()


@pytest.mark.parametrize("msg,ok", [("OD Happy Jump", True), ("OD FULL", True), ("OD HAPPY JUMP", True),   # t392u: any letter case
                                    ("od full", True), ("oD hApPy JuMp", True), ("OD XANAX1", False), ("OD HAPPY", False)])
def test_happy_jump_register_accepts_new_and_old_message(client, msg, ok):
    pid = 7913300 + abs(hash(msg + str(ok))) % 90
    price = [p for _, p in A.premium_options(A.POLICIES["fulljump"])][0]
    r = client.post("/api/register", json={"player_id": pid, "api_key": __import__("conftest").player_key(pid),
                                           "policy_type": "fulljump", "message": msg, "premium": price, "xanax_sent": price})
    if ok:
        assert r.status_code == 200, r.get_json()
    else:
        assert r.status_code == 400 and "Wrong message" in r.get_json()["error"], r.get_json()


def test_category_label_happy_jump_stack():
    """Customer-facing category label renamed 'Stack / Jump' -> 'Happy Jump / Stack'; internal id stack-jump unchanged."""
    assert 'data-quicknav-section="stack-jump">Happy Jump / Stack</a>' in HTML
    assert '{ id: "stack-jump", title: "Happy Jump / Stack", ids: ["stackcat", "fulljump"] }' in JS
    assert ">Stack / Jump<" not in HTML and 'title: "Stack / Jump"' not in JS


def test_optional_benefits_section_below_purchase_flow():
    """t363u: Overdose X, automatic claims and API/referral notes are grouped in 'Optional Benefits & Enhancements',
    placed after Customer Bonuses with referrals right after it; wording is unchanged."""
    hiw = HTML.index('id="how-it-works"')
    opt = HTML.index('id="optional-benefits"')
    ref = HTML.index('<div id="referrals"')
    kr = HTML.index('id="key-rules"')
    buy = HTML.index('id="buy-a-policy"')
    cb = HTML.index('id="customer-bonuses"')
    claim = HTML.index('<section id="claim-bot"')
    # t364u: How it works, Key Rules, Customer Bonuses, Optional Benefits, Referrals, Claim Bot
    assert buy < hiw < kr < cb < opt < ref < claim
    assert '<h2 class="text-2xl font-bold text-sky-400 mb-4">Optional Benefits &amp; Enhancements</h2>' in HTML
    sec = HTML[opt:ref]
    for s in ("Overdose X Perk", "<strong>Standard vs ODX:</strong>",
              "We automatically detect overdoses on every paid policy through the Torn API and file claims for you",
              'id="rule-api-key-odx"'):
        assert s in sec, s
    rules = HTML[kr:HTML.index('id="customer-bonuses"')]
    assert "Standard vs ODX" not in rules and "with or without an API key" not in rules
    assert "html.od-simple #rule-api-key-odx," in CSS


def test_optional_benefits_is_collapsible_like_key_rules():
    """t364u: #optional-benefits uses the same collapsible markup as #key-rules and starts collapsed."""
    import re
    def block(sid):
        i = HTML.index('<section id="%s"' % sid)
        return HTML[i:HTML.index("</button>", i)]
    norm = lambda b, sid: b.replace(sid, "X")
    kr = norm(block("key-rules"), "key-rules").replace("Key Rules", "T")
    ob = norm(block("optional-benefits"), "optional-benefits").replace("Optional Benefits &amp; Enhancements", "T")
    assert kr == ob, (kr, ob)
    assert '<div id="optional-benefits-body" class="collapse-body" hidden>' in HTML
    assert "openCollapsibleFromHash" in JS and 'classList.contains("collapsible-card")' in JS


# ---- t377u: no 10-minute EVENT_SLACK wait for payment-only auto-creation in simple mode -----------------------------

def _amakar(eid, ts, qty=2, msg="OD Happy Jump"):
    return {eid: {"timestamp": ts, "event": 'You were sent %dx Xanax from <a href="http://www.torn.com/profiles.php?XID=3456789">amakar</a>'
                  % qty + (" with the message: " + msg if msg else "")}}


def _state(conn, eid, pid=3456789):
    pol = [dict(r) for r in conn.execute("SELECT * FROM policies WHERE player_id = ?", (pid,))]
    unm = conn.execute("SELECT COUNT(*) FROM unmatched_payments WHERE event_id = ?", (eid,)).fetchone()[0]
    return pol, unm


def test_simple_mode_on_fresh_happy_jump_payment_auto_creates_immediately():
    now = int(time.time())
    conn = A.db()
    with conn:
        A._set_setting(conn, "simple_mode", "1")
        A._set_setting(conn, "unmatched_since", "0")
        conn.execute("DELETE FROM policies WHERE player_id = 3456789")
        act = A.process_events(conn, _amakar("t377-on-1", now - 30), now)
    pol, unm = _state(conn, "t377-on-1")
    conn.close()
    assert len(pol) == 1 and pol[0]["id"] in act
    assert pol[0]["policy_type"] == "fulljump" and pol[0]["status"] == "active" and pol[0]["premium"] == 2
    assert pol[0]["player_name"] == "amakar" and pol[0]["paid_at"] == now - 30 and unm == 0


def test_simple_mode_off_fresh_payment_still_waits_event_slack():
    now = int(time.time())
    conn = A.db()
    try:
        with conn:
            A._set_setting(conn, "simple_mode", "0")
            A._set_setting(conn, "unmatched_since", "0")
            conn.execute("DELETE FROM policies WHERE player_id = 3456789")
            ev = _amakar("t377-off-1", now - 30)
            A.process_events(conn, ev, now)
        pol, unm = _state(conn, "t377-off-1")
        assert pol == [] and unm == 0          # still inside the grace period: not unmatched, not created
        with conn:
            A.process_events(conn, ev, now + A.EVENT_SLACK + 5)
        pol, unm = _state(conn, "t377-off-1")
        assert pol == [] and unm == 1          # after EVENT_SLACK: unmatched for the owner, as before
    finally:
        with conn:
            A._set_setting(conn, "simple_mode", "1")
        conn.close()


def test_simple_mode_off_fresh_payment_can_still_match_late_registration():
    now = int(time.time())
    price = [p for _, p in A.premium_options(A.POLICIES["fulljump"])][0]
    conn = A.db()
    try:
        with conn:
            A._set_setting(conn, "simple_mode", "0")
            A._set_setting(conn, "unmatched_since", "0")
            conn.execute("DELETE FROM policies WHERE player_id = 3456789")
            ev = _amakar("t377-off-2", now - 30)
            A.process_events(conn, ev, now)
            conn.execute("""INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at,
                            end_time, max_claims, claims_used, status, duration_hours) VALUES (3456789, 'amakar', 'fulljump',
                            'OD Happy Jump', ?, ?, ?, 0, 1, 0, 'pending', 72)""", (price, price, now - 5))
            act = A.process_events(conn, ev, now + 30)
        pol, unm = _state(conn, "t377-off-2")
        assert len(pol) == 1 and pol[0]["id"] in act and pol[0]["status"] == "active" and unm == 0
    finally:
        with conn:
            A._set_setting(conn, "simple_mode", "1")
        conn.close()


def test_simple_mode_on_non_auto_created_payments_keep_grace_period():
    now = int(time.time())
    price = [p for _, p in A.premium_options(A.POLICIES["fulljump"])][0]
    conn = A.db()
    with conn:
        A._set_setting(conn, "simple_mode", "1")
        A._set_setting(conn, "unmatched_since", "0")
        conn.execute("DELETE FROM policies WHERE player_id = 3456789")
        wrong = _amakar("t377-wrongqty", now - 30, qty=price + 3)
        A.process_events(conn, wrong, now)
    pol, unm = _state(conn, "t377-wrongqty")
    assert pol == [] and unm == 0              # wrong amount: waits EVENT_SLACK before it is listed as unmatched
    with conn:
        A.process_events(conn, wrong, now + A.EVENT_SLACK + 5)
    pol, unm = _state(conn, "t377-wrongqty")
    conn.close()
    assert pol == [] and unm == 1


def test_simple_mode_on_pending_registration_checked_first():
    now = int(time.time())
    price = [p for _, p in A.premium_options(A.POLICIES["fulljump"])][0]
    conn = A.db()
    with conn:
        A._set_setting(conn, "simple_mode", "1")
        A._set_setting(conn, "unmatched_since", "0")
        conn.execute("DELETE FROM policies WHERE player_id = 3456789")
        cur = conn.execute("""INSERT INTO policies (player_id, player_name, policy_type, message, premium, xanax_sent, created_at,
                              end_time, max_claims, claims_used, status, duration_hours) VALUES (3456789, 'amakar', 'fulljump',
                              'OD Happy Jump', ?, ?, ?, 0, 1, 0, 'pending', 72)""", (price, price, now - 120))
        reg = cur.lastrowid
        act = A.process_events(conn, _amakar("t377-pending", now - 30), now)
    pol, unm = _state(conn, "t377-pending")
    conn.close()
    assert len(pol) == 1 and pol[0]["id"] == reg and reg in act and pol[0]["status"] == "active" and unm == 0
