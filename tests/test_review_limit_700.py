"""Customer reviews can be up to 700 characters (previously 300).

A 700-character review is accepted and stored intact on both the verified (key) form and the simple-mode open form;
701 characters is rejected with HTTP 400 and the updated message. Both review textareas allow 700 characters, and the
frontend JS does not enforce the old 300-character limit."""
import pytest

from conftest import A, ROOT, player_key
from helpers import make_policy

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
LIMIT_ERROR = "Write your testimonial (10-700 characters)."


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


def review(n):
    """Exactly n characters of plain text (letters and spaces, no links)."""
    unit = "Great service and fast payout. "
    return ((unit * (n // len(unit) + 1))[:n]).rstrip() + "!"   # no trailing space: the server trims whitespace


def stored(client, owner_headers):
    return client.get("/api/admin/testimonials?status=all", headers=owner_headers).get_json()["items"]


def keyed(client, pid, text):
    return client.post("/api/testimonials/submit", json={
        "api_key": player_key(pid), "text": text, "attribution": "anonymous", "consent": True})


def opened(client, text, ip):
    return client.post("/api/testimonials/submit", json={
        "text": text, "attribution": "anonymous", "consent": True}, environ_base={"REMOTE_ADDR": ip})


def test_limit_constant_is_700():
    assert A.TESTIMONIAL_MIN_CHARS == 10
    assert A.TESTIMONIAL_MAX_CHARS == 700


def test_keyed_700_characters_accepted_and_stored_intact(client, owner_headers):
    _set("simple_mode", "0")
    pid = 7910701
    make_policy(pid)
    text = review(700)
    assert len(text) == 700
    r = keyed(client, pid, text)
    assert r.status_code == 200, r.get_json()
    rows = [t for t in stored(client, owner_headers) if t["player_id"] == pid]
    assert len(rows) == 1 and rows[0]["text"] == text and len(rows[0]["text"]) == 700
    tid = rows[0]["id"]
    assert client.post("/api/admin/testimonials/%d/approve" % tid, headers=owner_headers).status_code == 200
    shown = {t["id"]: t for t in client.get("/api/testimonials").get_json()["testimonials"]}[tid]
    assert shown["text"] == text and len(shown["text"]) == 700          # published in full, not truncated


def test_keyed_701_characters_rejected(client, owner_headers):
    _set("simple_mode", "0")
    pid = 7910702
    make_policy(pid)
    r = keyed(client, pid, review(701))
    assert r.status_code == 400 and r.get_json()["error"] == LIMIT_ERROR
    assert [t for t in stored(client, owner_headers) if t["player_id"] == pid] == []
    # the old 300 limit no longer applies
    assert keyed(client, pid, review(301)).status_code == 200


def test_open_700_characters_accepted_and_stored_intact(client, owner_headers):
    _set("simple_mode", "1")
    text = review(700)
    r = opened(client, text, "10.70.0.1")
    assert r.status_code == 200, r.get_json()
    rows = stored(client, owner_headers)
    assert len(rows) == 1 and rows[0]["text"] == text and len(rows[0]["text"]) == 700


def test_open_701_characters_rejected(client, owner_headers):
    _set("simple_mode", "1")
    r = opened(client, review(701), "10.70.0.2")
    assert r.status_code == 400 and r.get_json()["error"] == LIMIT_ERROR
    assert stored(client, owner_headers) == []
    assert opened(client, review(500), "10.70.0.3").status_code == 200   # between the old and new limits


def test_both_review_forms_allow_700_characters():
    for tid in ("testimonial-open-text", "testimonial-text"):
        start = HTML.index('<textarea id="%s"' % tid)
        tag = HTML[start:HTML.index(">", start)]
        assert 'maxlength="700"' in tag, tag
        assert 'maxlength="300"' not in tag, tag
        assert 'placeholder="A few words about OD Insurance (10-700 characters, no links)"' in tag, tag
    assert "10-300 characters" not in HTML
    assert HTML.count('placeholder="A few words about OD Insurance (10-700 characters, no links)"') == 2


def test_frontend_js_has_no_old_review_limit():
    for fn in ("async function submitTestimonial()", "async function submitTestimonialOpen()"):
        seg = JS[JS.index(fn):JS.index("\n    }", JS.index(fn))]
        assert "slice(" not in seg and "substring(" not in seg, fn
    assert "10-300" not in JS
