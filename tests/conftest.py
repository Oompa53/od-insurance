"""Shared setup for the regression tests.

Everything runs against a throw-away data folder and SQLite database. Torn and Discord are replaced with fakes and
outgoing network calls are blocked, so no real API key, owner key or webhook is needed (or ever used).
Run from the repo root:  python -m pytest tests -q
"""
import os
import sys
import tempfile
import pathlib
import urllib.request

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="od-tests-")

os.environ["DATA_DIR"] = TMP
os.environ["DB_PATH"] = os.path.join(TMP, "test.db")
os.environ["RATE_LIMIT"] = "0"
for _k in ("TORN_OWNER_KEY", "DISCORD_WEBHOOK_URL", "NOTIFY_DISABLE", "BACKUP_KEEP", "PUBLIC_API_BASE", "ADMIN_SECRET"):
    os.environ.pop(_k, None)


def _no_network(*_a, **_k):
    raise OSError("network disabled in tests")


urllib.request.urlopen = _no_network   # safety net: nothing in the tests may reach Torn or Discord

sys.path.insert(0, str(ROOT))
import app as A  # noqa: E402

A.init_db()

OWNER_KEY = "OWNERKEY0000000K"   # fake, only meaningful to the fake Torn below


def player_key(pid):
    """A fake 16-character player key that encodes the player id: P + 7 digits + 8 letters."""
    return "P%07dSECRETKY" % pid


def fake_torn_user(key):
    k = str(key or "")
    if k == OWNER_KEY:
        return (A.OWNER_ID, "OompaX", True, (None, None))
    if len(k) == 16 and k.startswith("P") and k[1:8].isdigit():
        return (int(k[1:8]), "Player%s" % int(k[1:8]), True, (None, None))
    raise A.TornError("Incorrect key")


def fake_torn_request(url, params=None, key=None, owner_budget=False, budget_timeout=0):
    if url.endswith("/user/inventory"):
        return {"inventory": {"items": INVENTORY["items"], "timestamp": 1}, "_metadata": {}}
    if "personalstats" in url or (params or {}).get("selections") == "personalstats":
        return {"personalstats": {"drugs": {"overdoses": 0, "xanax": 0, "ecstasy": 0, "lsd": 0, "vicodin": 0}}}
    return {"profile": {"id": 1, "name": "P", "faction_id": 0}}


INVENTORY = {"items": []}
DISCORD_POSTS = []


def fake_discord_post(url, content):
    DISCORD_POSTS.append(content)
    return True, "HTTP 204"


A.torn_user = fake_torn_user
A.torn_request = fake_torn_request
A.load_owner_key = lambda: OWNER_KEY
A.user_access = lambda key: ("custom", True)
A.fetch_xanax_price = lambda *a, **k: None
A._discord_post = fake_discord_post


@pytest.fixture(scope="session")
def app_module():
    return A


@pytest.fixture()
def client():
    return A.app.test_client()


@pytest.fixture(autouse=True)
def _reset_limits():
    A.RATE_LIMIT_ENABLED = False
    A.RATE_LIMITER.reset()
    A._owner_auth_failures.clear()
    yield
    A.RATE_LIMIT_ENABLED = False
    A.RATE_LIMITER.reset()
    A._owner_auth_failures.clear()


@pytest.fixture()
def owner_headers(client):
    r = client.post("/api/admin/login", json={"api_key": OWNER_KEY})
    assert r.status_code == 200, r.get_json()
    return {"Authorization": "Bearer " + r.get_json()["token"]}


@pytest.fixture()
def placeholder_webhook():
    """A Discord-looking URL in the temp data folder (never contacted: _discord_post is faked)."""
    path = os.path.join(TMP, "discord_webhook.txt")
    with open(path, "w") as f:
        f.write(A.DISCORD_WEBHOOK_PREFIXES[0] + "placeholder-not-a-webhook")
    DISCORD_POSTS.clear()
    yield
    os.unlink(path)


def sent():
    A.notify_wait(5)
    out = list(DISCORD_POSTS)
    DISCORD_POSTS.clear()
    return out
