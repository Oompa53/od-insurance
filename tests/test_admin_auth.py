"""Owner authentication on every /api/admin/* route, login/logout, rate limits, and auth-before-body checks."""
import re

import pytest

from conftest import A, OWNER_KEY, player_key


def _admin_urls():
    for rule in A.app.url_map.iter_rules():
        path = str(rule.rule)
        if not path.startswith("/api/admin/") or path == "/api/admin/login":
            continue
        url = re.sub(r"<int:\w+>", "1", re.sub(r"<(?:string:)?(\w+)>", "x", path))
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            yield method, path, url


ADMIN_URLS = list(_admin_urls())


def test_there_are_admin_routes():
    assert len(ADMIN_URLS) > 20


@pytest.mark.parametrize("method,path,url", ADMIN_URLS, ids=["%s %s" % (m, p) for m, p, _ in ADMIN_URLS])
def test_admin_route_refuses_without_owner(client, method, path, url):
    r = client.open(url, method=method, json={})
    # 404 only where the URL itself names something that does not exist (unknown action / report name)
    assert r.status_code in (401, 404), (method, path, r.status_code, r.get_data(as_text=True)[:200])
    assert r.status_code != 404 or "Not found" in r.get_data(as_text=True)


@pytest.mark.parametrize("method,path,url", ADMIN_URLS, ids=["%s %s" % (m, p) for m, p, _ in ADMIN_URLS])
def test_admin_route_refuses_player_key(client, method, path, url):
    r = client.open(url, method=method, json={"api_key": player_key(7100001)})
    assert r.status_code in (401, 403, 404), (method, path, r.status_code)


def test_login_logout_and_token(client):
    r = client.post("/api/admin/login", json={"api_key": OWNER_KEY})
    assert r.status_code == 200
    tok = r.get_json()["token"]
    assert OWNER_KEY not in r.get_data(as_text=True)
    h = {"Authorization": "Bearer " + tok}
    assert client.get("/api/admin/dashboard", headers=h).status_code == 200
    assert client.get("/api/admin/dashboard", headers={"Authorization": "Bearer " + tok[:-2] + "xx"}).status_code == 401
    assert client.post("/api/admin/logout", headers=h).status_code == 200
    assert client.get("/api/admin/dashboard", headers=h).status_code == 401
    assert client.post("/api/admin/logout").status_code == 401


def test_player_cannot_log_in_as_owner(client):
    r = client.post("/api/admin/login", json={"api_key": player_key(7100002)})
    assert r.status_code in (401, 403)
    assert "token" not in (r.get_json() or {})


def test_x_admin_token_header_no_longer_accepted(client, owner_headers):
    tok = owner_headers["Authorization"][7:]
    assert client.get("/api/admin/dashboard", headers={"X-Admin-Token": tok}).status_code == 401
    assert client.get("/api/admin/dashboard", headers=owner_headers).status_code == 200


@pytest.mark.parametrize("url,body", [
    ("/api/admin/sales", None),
    ("/api/admin/sales", {"sales_open": "maybe"}),
    ("/api/admin/notify", None),
    ("/api/admin/notify", {"enabled": "yes"}),
    ("/api/admin/referrals/settings", None),
    ("/api/admin/daily/settings", {"reserve_threshold": "abc"}),
])
def test_owner_check_comes_before_body_validation(client, url, body):
    if body is None:
        r = client.post(url, data="not json", content_type="text/plain")
    else:
        r = client.post(url, json=body)
    assert r.status_code == 401, (url, r.status_code, r.get_json())


def test_owner_body_validation_still_applies(client, owner_headers):
    assert client.post("/api/admin/sales", headers=owner_headers, json={"sales_open": "maybe"}).status_code == 400
    assert client.post("/api/admin/notify", headers=owner_headers, json={"enabled": "yes"}).status_code == 400


def test_failed_owner_auth_is_rate_limited_per_ip(client):
    A.RATE_LIMIT_ENABLED = True
    codes = [client.get("/api/admin/dashboard", json={"api_key": "BADKEY0000000000"},
                        environ_base={"REMOTE_ADDR": "10.1.0.1"}).status_code for _ in range(40)]
    assert 429 in codes


def test_failed_owner_auth_has_a_global_cap(client):
    A.RATE_LIMIT_ENABLED = True
    codes = [client.post("/api/admin/sales", json={"api_key": "BADKEY0000000000", "sales_open": True},
                         environ_base={"REMOTE_ADDR": "10.2.%d.1" % i}).status_code for i in range(30)]
    assert 429 in codes
    # while the cap is hit, even the right key is refused
    r = client.post("/api/admin/login", json={"api_key": OWNER_KEY}, environ_base={"REMOTE_ADDR": "10.3.0.1"})
    assert r.status_code == 429
