"""t440u: review attribution choices (Public / Limited / Anonymous) + required consent checkbox.
Public shows Torn username + [player ID]; Limited shows the username only; Anonymous shows 'Verified customer' and the
public API never carries the hidden name or player ID. Consent is required server-side."""
import sqlite3
import time

import pytest

from conftest import A, ROOT, player_key
from helpers import make_policy

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
LABELS = ("Public: Display my Torn username and player ID.", "Limited: Display my Torn username only.",
          "Anonymous: Display as a verified customer without identifying me.")
TEXT = "Paid quickly and the owner was very helpful."


def _set(key, value):
    conn = A.db()
    with conn:
        if value is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            A._set_setting(conn, key, value)
    conn.close()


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
    _set("simple_mode", None)


def keyed(client, pid, **extra):
    body = {"api_key": player_key(pid), "text": TEXT}
    body.update(extra)
    return client.post("/api/testimonials/submit", json=body)


def opened(client, ip="10.20.0.1", **extra):
    body = {"text": TEXT}
    body.update(extra)
    return client.post("/api/testimonials/submit", json=body, environ_base={"REMOTE_ADDR": ip})


def admin_row(client, owner_headers, pid=None):
    items = client.get("/api/admin/testimonials?status=all", headers=owner_headers).get_json()["items"]
    if pid is not None:
        items = [t for t in items if t["player_id"] == pid]
    return items[0]


def approve_all(client, owner_headers):
    for t in client.get("/api/admin/testimonials?status=pending", headers=owner_headers).get_json()["items"]:
        assert client.post("/api/admin/testimonials/%d/approve" % t["id"], headers=owner_headers).status_code == 200


def public(client):
    return client.get("/api/testimonials").get_json()["testimonials"]


# ---- markup ---------------------------------------------------------------------------------------------------------

def _form(form_id):
    i = HTML.index('id="%s"' % form_id)
    return HTML[i:HTML.index("</form>", i)]



def test_both_forms_have_verbatim_choices_and_unchecked_consent():
    for form_id, prefix in (("testimonial-form", "testimonial"), ("testimonial-open-form", "testimonial-open")):
        seg = _form(form_id)
        for label in LABELS:
            assert seg.count(label) == 1, (form_id, label)
        for v in ("public", "limited", "anonymous"):
            assert 'type="radio" name="%s-attribution" id="%s-attr-%s" value="%s"' % (prefix, prefix, v, v) in seg
        # Anonymous is preselected (the old default hid the name); Public / Limited are not.
        anon = seg[seg.index('id="%s-attr-anonymous"' % prefix):]
        anon = anon[:anon.index(">")]
        assert " checked" in anon
        for v in ("public", "limited"):
            tag = seg[seg.index('id="%s-attr-%s"' % (prefix, v)):]
            assert " checked" not in tag[:tag.index(">")]
        i = seg.index('id="%s-consent"' % prefix)
        c = seg[seg.rindex("<input", 0, i):seg.index(">", i) + 1]
        assert 'type="checkbox"' in c and "checked" not in c, c          # consent starts UNCHECKED
    assert "Show my Torn name with my testimonial" not in HTML
    for bad in (" onclick=", " onsubmit=", " onchange=", " style="):
        assert bad not in HTML.lower()


def test_frontend_blocks_without_consent_and_sends_choice():
    assert "Please tick the consent box to agree that your review may be published on this site." in JS
    assert JS.count("if (!choice.consent) { say(TESTIMONIAL_CONSENT_NEEDED, false); return; }") == 2
    assert "attribution: choice.attribution, consent: true" in JS
    assert 't.attribution === "public" && t.player_id' in JS


# ---- keyed (verified) form ------------------------------------------------------------------------------------------

def test_keyed_requires_consent(client, owner_headers):
    _set("simple_mode", "0")
    make_policy(7910001)
    for extra in ({}, {"consent": False}, {"consent": "no"}, {"consent": 0}, {"attribution": "public"}):
        r = keyed(client, 7910001, **extra)
        assert r.status_code == 400 and r.get_json()["error"] == A.TESTIMONIAL_CONSENT_REQUIRED, extra
    assert client.get("/api/admin/testimonials?status=all", headers=owner_headers).get_json()["items"] == []


def test_keyed_invalid_attribution_rejected(client):
    _set("simple_mode", "0")
    make_policy(7910002)
    for bad in ("everyone", "PUBLIC ".strip() + "x", 1, ["public"], {"a": 1}):
        r = keyed(client, 7910002, consent=True, attribution=bad)
        assert r.status_code == 400 and r.get_json()["error"] == A.TESTIMONIAL_ATTRIBUTION_ERROR, bad


def test_keyed_public_limited_anonymous_display_and_no_leaks(client, owner_headers):
    _set("simple_mode", "0")
    pids = {"public": 7910011, "limited": 7910012, "anonymous": 7910013}
    for attr, pid in pids.items():
        make_policy(pid)
        r = keyed(client, pid, consent=True, attribution=attr, text=TEXT + " " + attr)
        assert r.status_code == 200, r.get_json()
        row = admin_row(client, owner_headers, pid)
        assert row["attribution"] == attr and row["consent_given"] is True and row["consent_at"]
        assert row["player_name"] == "Player%d" % pid and row["player_id"] == pid     # owner still sees the real customer
    approve_all(client, owner_headers)
    shown = {t["text"].split()[-1].rstrip("."): t for t in public(client)}
    pub, lim, anon = shown["public"], shown["limited"], shown["anonymous"]
    assert pub["name"] == "Player7910011" and pub["player_id"] == 7910011 and pub["attribution"] == "public"
    assert lim["name"] == "Player7910012" and "player_id" not in lim and lim["attribution"] == "limited"
    assert anon["name"] is None and "player_id" not in anon and anon["attribution"] == "anonymous"
    raw = client.get("/api/testimonials").get_data(as_text=True)
    assert "Player7910013" not in raw and "7910013" not in raw          # anonymous: neither name nor ID
    assert '"player_id":7910012' not in raw.replace(" ", "")             # limited: no player ID field
    assert all("player_name" not in t and "consent_at" not in t for t in public(client))


def test_keyed_legacy_client_show_name_maps_to_limited_or_anonymous(client, owner_headers):
    _set("simple_mode", "0")
    make_policy(7910021)
    make_policy(7910022)
    assert keyed(client, 7910021, consent=True, show_name=True).status_code == 200
    assert keyed(client, 7910022, consent=True, show_name=False).status_code == 200
    assert admin_row(client, owner_headers, 7910021)["attribution"] == "limited"
    assert admin_row(client, owner_headers, 7910022)["attribution"] == "anonymous"


def test_consent_checked_after_key_check(client):
    _set("simple_mode", "0")
    assert client.post("/api/testimonials/submit", json={"text": TEXT}).status_code == 401


# ---- open (simple mode) form ----------------------------------------------------------------------------------------

def test_open_requires_consent(client, owner_headers):
    _set("simple_mode", "1")
    for i, extra in enumerate(({}, {"consent": False}, {"attribution": "limited", "name": "Ann"})):
        r = opened(client, ip="10.21.0.%d" % i, **extra)
        assert r.status_code == 400 and r.get_json()["error"] == A.TESTIMONIAL_CONSENT_REQUIRED, extra
    assert client.get("/api/admin/testimonials?status=all", headers=owner_headers).get_json()["items"] == []


def test_open_invalid_attribution_rejected(client):
    _set("simple_mode", "1")
    r = opened(client, consent=True, attribution="secret")
    assert r.status_code == 400 and r.get_json()["error"] == A.TESTIMONIAL_ATTRIBUTION_ERROR


def test_open_attribution_display(client, owner_headers):
    _set("simple_mode", "1")
    assert opened(client, ip="10.22.0.1", consent=True, attribution="limited", name="Limited Lou",
                  text=TEXT + " limited").status_code == 200
    assert opened(client, ip="10.22.0.2", consent=True, attribution="public", name="Public Pat",
                  text=TEXT + " public", player_id=123456).status_code == 200
    assert opened(client, ip="10.22.0.3", consent=True, attribution="anonymous", name="Hidden Hal",
                  text=TEXT + " anonymous").status_code == 200
    rows = client.get("/api/admin/testimonials?status=all", headers=owner_headers).get_json()["items"]
    by = {t["attribution"]: t for t in rows}
    assert by["anonymous"]["player_name"] is None                 # anonymous: the typed name is not kept
    assert by["limited"]["player_name"] == "Limited Lou" and all(t["consent_given"] for t in rows)
    approve_all(client, owner_headers)
    shown = {t["text"].split()[-1].rstrip("."): t for t in public(client)}
    assert shown["limited"]["name"] == "Limited Lou" and "player_id" not in shown["limited"]
    assert shown["public"]["name"] == "Public Pat" and "player_id" not in shown["public"]   # unverified: no ID exists
    assert shown["anonymous"]["name"] is None and "player_id" not in shown["anonymous"]
    assert "Hidden Hal" not in client.get("/api/testimonials").get_data(as_text=True)


def test_open_honeypot_still_stores_nothing(client, owner_headers):
    _set("simple_mode", "1")
    assert opened(client, website="http://spam").status_code == 200
    assert client.get("/api/admin/testimonials?status=all", headers=owner_headers).get_json()["items"] == []


# ---- legacy rows + migration ----------------------------------------------------------------------------------------

def test_legacy_rows_keep_previous_display(client, owner_headers):
    now = int(time.time())
    conn = A.db()
    with conn:
        conn.execute("""INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at, verified, attribution)
                        VALUES (7910031, 'LegacyNamed', 1, 'Legacy named review text', 'approved', ?, 1, 'limited')""", (now,))
        conn.execute("""INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at, verified, attribution)
                        VALUES (7910032, 'LegacyHidden', 0, 'Legacy hidden review text', 'approved', ?, 1, 'anonymous')""", (now,))
    conn.close()
    shown = {t["text"]: t for t in public(client)}
    assert shown["Legacy named review text"]["name"] == "LegacyNamed" and "player_id" not in shown["Legacy named review text"]
    assert shown["Legacy hidden review text"]["name"] is None
    rows = client.get("/api/admin/testimonials?status=all", headers=owner_headers).get_json()["items"]
    assert all(t["consent_given"] is False for t in rows)


def test_migration_is_idempotent_and_maps_legacy_rows(tmp_path):
    db = tmp_path / "legacy.db"
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE testimonials (id INTEGER PRIMARY KEY AUTOINCREMENT, player_id INTEGER, player_name TEXT,
            show_name INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at INTEGER NOT NULL, reviewed_at INTEGER, verified INTEGER NOT NULL DEFAULT 1);
        INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at) VALUES (1, 'A', 1, 'named one', 'approved', 1);
        INSERT INTO testimonials (player_id, player_name, show_name, text, status, created_at) VALUES (2, 'B', 0, 'hidden one', 'approved', 2);
    """)
    A.init_testimonial_schema(c)
    A.init_testimonial_schema(c)
    rows = [dict(r) for r in c.execute("SELECT player_name, attribution, consent_given, consent_at FROM testimonials ORDER BY id")]
    c.close()
    assert rows == [{"player_name": "A", "attribution": "limited", "consent_given": 0, "consent_at": None},
                    {"player_name": "B", "attribution": "anonymous", "consent_given": 0, "consent_at": None}]


def test_admin_list_needs_owner(client):
    assert client.get("/api/admin/testimonials?status=all").status_code == 401
