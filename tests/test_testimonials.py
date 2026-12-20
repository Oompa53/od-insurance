"""Customer testimonials: verified key + paid policy, plain text, one pending at a time, rate limited, owner review,
public list of approved ones only (HTML-escaped by the server). The key is never stored."""
import glob
import os
import subprocess
import sys

from conftest import A, ROOT, TMP, player_key, sent
from helpers import make_policy
import pytest


@pytest.fixture(autouse=True, scope="module")
def _full_page_mode():
    """These are the verified (full page) testimonial rules: simple_mode off. tests/test_simple_mode.py covers simple mode."""
    conn = A.db()
    with conn:
        A._set_setting(conn, "simple_mode", "0")
    conn.close()
    yield
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM settings WHERE key = 'simple_mode'")
    conn.close()

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")


def submit(client, pid, text="Fast payout after my overdose, very fair.", show=False, key=None):
    return client.post("/api/testimonials/submit", json={"api_key": key or player_key(pid), "text": text, "show_name": show, "consent": True})


def public(client):
    return client.get("/api/testimonials").get_json()["testimonials"]


def test_needs_a_key_and_a_paid_policy(client):
    assert client.post("/api/testimonials/submit", json={"text": "Great service, recommended."}).status_code == 401
    assert submit(client, 7900001, key="BADKEYBADKEYBADK").status_code in (400, 401, 403)   # Torn says the key is wrong
    r = submit(client, 7900001)                        # verified key, but never bought
    assert r.status_code == 403 and "bought at least one policy" in r.get_json()["error"]
    pid = make_policy(7900002)
    conn = A.db()
    with conn:
        conn.execute("UPDATE policies SET paid_at = NULL, status = 'pending' WHERE id = ?", (pid,))
    conn.close()
    assert submit(client, 7900002).status_code == 403  # unpaid registration does not count


def test_text_rules(client):
    make_policy(7900003)
    for bad in ("short", "x" * 301, "Great, see https://example.com", "visit www.example.com now", 12345):
        r = submit(client, 7900003, text=bad)
        assert r.status_code == 400, bad
    assert public(client) == [] or all("example" not in t["text"] for t in public(client))


def test_flow_pending_approve_public_reject_delete(client, owner_headers):
    make_policy(7900004)
    r = submit(client, 7900004, text="  <b>Paid</b> in   minutes &\n thanks!  ", show=True)
    assert r.status_code == 200 and r.get_json()["message"] == "Thank you! Your testimonial will appear after review."
    assert submit(client, 7900004).status_code == 409                       # one pending at a time
    before = [t["id"] for t in public(client)]
    items = client.get("/api/admin/testimonials", headers=owner_headers).get_json()["items"]
    mine = [t for t in items if t["player_id"] == 7900004]
    assert len(mine) == 1 and mine[0]["status"] == "pending" and mine[0]["show_name"] is True
    assert mine[0]["text"] == "<b>Paid</b> in minutes & thanks!"            # stored as plain text, whitespace collapsed
    assert mine[0]["player_name"] == "Player7900004"                      # the name comes from Torn
    tid = mine[0]["id"]
    assert tid not in before                                               # nothing public before approval
    assert client.post("/api/admin/testimonials/%d/approve" % tid, headers=owner_headers).status_code == 200
    shown = {t["id"]: t for t in public(client)}[tid]
    assert shown["text"] == "&lt;b&gt;Paid&lt;/b&gt; in minutes &amp; thanks!"   # escaped by the server
    assert shown["name"] == "Player7900004" and "player_id" not in shown
    assert submit(client, 7900004, text="Second one after approval is fine.").status_code == 200
    assert client.post("/api/admin/testimonials/%d/reject" % tid, headers=owner_headers).status_code == 200
    assert tid not in [t["id"] for t in public(client)]
    assert client.post("/api/admin/testimonials/%d/delete" % tid, headers=owner_headers).status_code == 200
    assert client.post("/api/admin/testimonials/%d/delete" % tid, headers=owner_headers).status_code == 404


def test_hidden_name_shows_as_verified_customer(client, owner_headers):
    make_policy(7900005)
    assert submit(client, 7900005, text="Simple and honest insurance.", show=False).status_code == 200
    tid = [t for t in client.get("/api/admin/testimonials", headers=owner_headers).get_json()["items"] if t["player_id"] == 7900005][0]["id"]
    client.post("/api/admin/testimonials/%d/approve" % tid, headers=owner_headers)
    shown = {t["id"]: t for t in public(client)}[tid]
    assert shown["name"] is None


def test_admin_routes_need_owner(client):
    assert client.get("/api/admin/testimonials").status_code == 401
    assert client.post("/api/admin/testimonials/1/approve").status_code == 401
    assert client.post("/api/admin/testimonials/1/approve", json={"api_key": player_key(7900006)}).status_code in (401, 403)


def test_per_player_rate_limit(client):
    make_policy(7900007)
    A.RATE_LIMIT_ENABLED = True
    codes = [submit(client, 7900007, text="bad").status_code for _ in range(6)]
    assert codes[:5] == [400] * 5 and codes[5] == 429


def test_key_never_stored(client):
    make_policy(7900008)
    submit(client, 7900008, text="The key must not be stored anywhere.")
    conn = A.db()
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    conn.close()
    blob = b"".join(open(f, "rb").read() for f in glob.glob(os.path.join(TMP, "*.db*")))
    assert player_key(7900008).encode() not in blob


def test_daily_summary_mentions_waiting_testimonials():
    conn = A.db()
    n = A.testimonials_pending_count(conn)
    txt = A.daily_summary_text(conn)
    conn.close()
    assert n >= 1 and ("Testimonials waiting for review: %d" % n) in txt


def test_cli_list_and_review():
    env = dict(os.environ, NOTIFY_DISABLE="all")
    run = lambda *a: subprocess.run([sys.executable, str(ROOT / "app.py"), *a], capture_output=True, text=True, env=env, timeout=120)
    out = run("testimonials", "pending")
    assert out.returncode == 0 and "pending" in out.stdout, out.stdout + out.stderr
    tid = int(out.stdout.split("#", 1)[1].split()[0])
    out = run("testimonial", "approve", str(tid))
    assert out.returncode == 0 and "approved" in out.stdout
    assert run("testimonial", "frobnicate", "1").returncode == 1
    assert run("testimonials", "nonsense").returncode == 1


def test_page_markup():
    assert 'id="testimonials" class="hidden ' in HTML               # hidden until the server returns approved ones
    assert 'data-submit="submitTestimonial"' in HTML and 'maxlength="300"' in HTML
    for label in ("Public: Display my Torn username and player ID.", "Limited: Display my Torn username only.",
                  "Anonymous: Display as a verified customer without identifying me."):
        assert label in HTML                                           # t440u attribution choices
    assert 'id="testimonial-consent"' in HTML and 'id="testimonial-show-name"' not in HTML
    assert 'id="od-testimonials"' in HTML and HTML.index('id="dash-settings"') < HTML.index('id="od-testimonials"') < HTML.index('id="od-howto"')
    seg = JS[JS.index("async function loadTestimonials("):JS.index("function updateTestimonialForm(")]
    assert "/api/testimonials" in seg and 'sec.classList.add("hidden")' in seg
    assert "testimonial" not in HTML.lower().split('id="testimonials-list"')[1].split("</section>")[0].replace("testimonials-list", "")  # no placeholder content

def test_share_your_experience_is_right_under_select_your_policy():
    """t394u: the simple-mode 'Share your experience' section sits right under Select Your Policy."""
    share_tag = '<section id="share-testimonial"'
    assert HTML.count(share_tag) == 1
    share = HTML.index(share_tag)
    buy = HTML.index('<div id="buy-a-policy">')
    buy_end = HTML.index("\n  </div>", HTML.index('<div class="mb-10" id="policy-cards">'))
    status = HTML.index('<section id="customer-status"')   # t401u: Compare Policies removed; Customer status now follows
    assert buy < buy_end < share < status
    # nothing but comments/whitespace between the end of Select Your Policy and the section
    import re
    between = HTML[buy_end + len("\n  </div>"):share]
    assert re.sub(r"<!--.*?-->", "", between, flags=re.S).strip() == "", between
    for later in ('<section id="customer-status"', '<section id="how-it-works"', '<section id="claim-bot"',
                  '<section id="owner-dashboard"', '<section id="contact"'):   # t451u: reviews moved above Select Your Policy
        assert share < HTML.index(later), later
    seg = HTML[share:HTML.index("</section>", share)]
    assert '<summary class="od-feedback-title">Your feedback matters — tell us how we did!</summary>' in seg   # t399u
    assert "Share your experience</summary>" not in seg
    assert '<button type="submit" id="testimonial-open-submit" class="od-btn od-btn-feedback mt-3">Send testimonial</button>' in seg
    css = (ROOT / "static" / "od-body.css").read_text(encoding="utf-8")
    for rule in ("#share-testimonial .od-feedback-title", "#share-testimonial .od-btn-feedback", "#share-testimonial .od-btn-feedback:hover"):
        assert rule in css, rule
    assert 'class="od-simple-only card rounded-xl p-6 mb-8"' in seg
    assert 'data-submit="submitTestimonialOpen"' in seg
