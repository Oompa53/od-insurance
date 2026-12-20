"""OIB-128: Owner Dashboard review moderation is front and center.
The dashboard payload carries the pending review count, the top "Needs your attention" bar has a "Pending reviews" pill
that jumps to the moderation card, the card is placed on the Operations view and loads when the dashboard opens."""
import re

import pytest

from conftest import A, ROOT, player_key
from helpers import make_policy

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
TEXT = "Quick payout and friendly help, thank you very much."


def _wipe():
    conn = A.db()
    with conn:
        conn.execute("DELETE FROM testimonials")
        conn.execute("DELETE FROM testimonial_ip_hits")
    conn.close()


@pytest.fixture(autouse=True)
def clean():
    _wipe()
    yield
    _wipe()


def pending(client, owner_headers):
    r = client.get("/api/admin/dashboard", headers=owner_headers)
    assert r.status_code == 200
    return r.get_json()["testimonials_pending"]


def submit(client, pid, attribution="anonymous"):
    make_policy(pid)
    r = client.post("/api/testimonials/submit", json={"api_key": player_key(pid), "text": TEXT,
                                                     "attribution": attribution, "consent": True})
    assert r.status_code == 200, r.get_json()
    conn = A.db()
    tid = conn.execute("SELECT MAX(id) FROM testimonials").fetchone()[0]
    conn.close()
    return tid


OWNER = [None]


def act(client, owner_headers, tid, action):
    r = client.post("/api/admin/testimonials/%d/%s" % (tid, action), headers=owner_headers)
    assert r.status_code == 200, r.get_json()


def test_dashboard_requires_owner(client):
    assert client.get("/api/admin/dashboard").status_code == 401


def test_pending_count_follows_submit_publish_reject_delete(client, owner_headers):
    OWNER[0] = owner_headers
    assert pending(client, owner_headers) == 0
    a = submit(client, 7910001, "public")
    assert pending(client, owner_headers) == 1
    b = submit(client, 7910002, "limited")
    c = submit(client, 7910003, "anonymous")
    assert pending(client, owner_headers) == 3
    # the admin list reports the same count
    assert client.get("/api/admin/testimonials", headers=owner_headers).get_json()["pending"] == 3
    act(client, owner_headers, a, "approve")          # publish
    assert pending(client, owner_headers) == 2
    act(client, owner_headers, b, "reject")
    assert pending(client, owner_headers) == 1
    act(client, owner_headers, c, "delete")
    assert pending(client, owner_headers) == 0
    # un-publishing (rejecting an approved review) does not make it pending again
    act(client, owner_headers, a, "reject")
    assert pending(client, owner_headers) == 0
    # a rejected review can still be published later; the count stays 0
    act(client, owner_headers, b, "approve")
    assert pending(client, owner_headers) == 0


def test_pending_count_matches_rows_and_admin_rows_carry_details(client, owner_headers):
    OWNER[0] = owner_headers
    tid = submit(client, 7910010, "public")
    d = client.get("/api/admin/dashboard", headers=owner_headers).get_json()
    rows = client.get("/api/admin/testimonials?status=pending", headers=owner_headers).get_json()["items"]
    assert d["testimonials_pending"] == len(rows) == 1
    row = [r for r in rows if r["id"] == tid][0]
    assert row["attribution"] == "public" and "verified" in row and "player_name" in row and "player_id" in row
    assert row["consent_given"] is True and row["created_at"] and row["text"] == TEXT


def test_dashboard_payload_keeps_existing_keys(client, owner_headers):
    d = client.get("/api/admin/dashboard", headers=owner_headers).get_json()
    for k in ("summary", "stats", "claims", "unmatched", "refunds", "forwards", "pending_payments", "overdoses",
              "hj_refunds_eligible", "generated_at", "testimonials_pending"):
        assert k in d, k


def _fn(name):
    i = JS.index("function " + name + "(")
    j = JS.index("\n    }\n", i)
    return JS[i:j]


def test_pending_reviews_pill_in_attention_bar():
    seg = _fn("odRenderAttention")
    assert '["Pending reviews", Number(d.testimonials_pending || 0), "od-testimonials"]' in seg
    # sits alongside the existing pills
    for label in ("Claims needing review", "Claims to pay", "Unmatched payments", "Forwarded events", "Refunds owed",
                  "Happy Jump refunds"):
        assert '"%s"' % label in seg, label
    assert 'data-click="odGo"' in seg
    go = _fn("odGo")
    assert 'id === "od-testimonials"' in go and "odOpenPendingReviews()" in go
    opener = _fn("odOpenPendingReviews")
    assert 'f.value = "pending"' in opener and "loadTestimonialsAdmin()" in opener and 'odPlaceTestimonials("ops")' in opener


def test_reviews_card_moves_to_operations_needs_attention():
    place = _fn("odPlaceTestimonials")
    assert 'document.getElementById("od-sec-claims")' in place and "insertBefore(card, claims)" in place
    # Settings keeps the card where the markup has it (existing tests open Settings to moderate)
    assert 'document.getElementById("od-howto")' in place
    assert 'id="od-testimonials"' in HTML and HTML.index('id="dash-settings"') < HTML.index('id="od-testimonials"')
    tab = _fn("showDashTab")
    assert "odPlaceTestimonials(tab)" in tab


def test_reviews_load_automatically_when_dashboard_opens():
    i = JS.index("async function loadDashboard()")
    seg = JS[i:JS.index("function odDashPage", i) if "function odDashPage" in JS[i:] else i + 40000]
    assert "odRenderAttention(d)" in seg
    tail = seg[seg.index("odRenderAttention(d)"):]
    assert "loadTestimonialsAdmin()" in tail[:800]
    assert "d.testimonials_pending" in tail[:800]


def test_card_header_badge_and_row_details_and_actions():
    assert 'id="od-testimonial-pending-count"' in HTML
    assert 'id="od-testimonial-filter"' in HTML and 'id="od-testimonial-list"' in HTML
    i = JS.index("async function loadTestimonialsAdmin()")
    seg = JS[i:JS.index("async function testimonialAction", i)]
    for needle in ("Publish", "Reject", "Delete", "Consent given", "No consent recorded", "Unverified", "Public",
                   "Limited", "Anonymous", "fmtCentral(t.created_at)", "esc(t.text)", "Player ID"):
        assert needle in seg, needle
    assert "odSetTestimonialPending(d.pending)" in seg
    act_seg = JS[JS.index("async function testimonialAction"):JS.index("async function testimonialAction") + 1500]
    assert "loadDashboard()" in act_seg          # pill/badge refresh after publish/reject/delete


def test_strict_csp_markup_unchanged_style():
    card = HTML[HTML.index('id="od-testimonials"'):HTML.index('id="od-howto"')]
    assert "onclick=" not in card and "style=" not in card and "<script" not in card
    assert not re.search(r"\son[a-z]+=", card)
