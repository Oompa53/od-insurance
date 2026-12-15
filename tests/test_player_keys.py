"""Players' Torn API keys are used for one check and then dropped: never stored, never logged, never echoed back."""
import glob
import logging
import os

import pytest

from conftest import A, TMP, player_key
from helpers import NOW, make_policy, od_event

PID = 7400001
KEY = player_key(PID)
ROUTES = [
    ("/api/validate-key", {"api_key": KEY}),
    ("/api/register", {"api_key": KEY, "player_id": PID, "policy_type": "xanax1"}),
    ("/api/claim/manual", {"api_key": KEY, "event_text": od_event(NOW - 900)}),
    ("/api/history/%d" % PID, {"api_key": KEY}),
    ("/api/referral/me", {"api_key": KEY}),
]


@pytest.fixture()
def capture_logs():
    records = []

    class H(logging.Handler):
        def emit(self, record):
            records.append(self.format(record))

    h = H(level=logging.DEBUG)
    root = logging.getLogger()
    old = root.level
    root.addHandler(h)
    root.setLevel(logging.DEBUG)
    yield records
    root.removeHandler(h)
    root.setLevel(old)


def _db_bytes():
    out = b""
    for f in glob.glob(os.path.join(TMP, "*.db*")):
        with open(f, "rb") as fh:
            out += fh.read()
    return out


def test_player_key_never_stored_logged_or_echoed(client, capture_logs):
    make_policy(PID)
    for url, body in ROUTES:
        r = client.post(url, json=body)
        assert KEY not in r.get_data(as_text=True), url
    conn = A.db()
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    conn.close()
    assert KEY.encode() not in _db_bytes()
    assert not any(KEY in line for line in capture_logs)


def test_player_key_not_leaked_when_torn_fails(client, capture_logs, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("simulated failure " + str(a)[:0])
    monkeypatch.setattr(A, "torn_user", boom)
    A.app.config["PROPAGATE_EXCEPTIONS"] = False
    try:
        for url, body in ROUTES:
            r = client.post(url, json=body)
            assert KEY not in r.get_data(as_text=True), url
    finally:
        A.app.config["PROPAGATE_EXCEPTIONS"] = None
    assert not any(KEY in line for line in capture_logs)
    assert KEY.encode() not in _db_bytes()


def test_keys_are_not_read_from_the_query_string(client):
    r = client.get("/api/history/%d?api_key=%s" % (PID, KEY))
    assert r.status_code in (401, 405)


def test_owner_key_never_reaches_the_page(client):
    from conftest import OWNER_KEY
    for url in ("/", "/config.js", "/static/app.js", "/healthz", "/api/status"):
        assert OWNER_KEY not in client.get(url).get_data(as_text=True), url
