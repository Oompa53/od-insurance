"""Strict Content-Security-Policy, security headers, static allowlist, favicon, /healthz, and a page with no inline code."""
import re

import pytest

from conftest import A, ROOT

HTML = (ROOT / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
ALL = HTML + JS + (ROOT / "static" / "od-referrals.js").read_text(encoding="utf-8")


def test_csp_header(client):
    csp = client.get("/").headers.get("Content-Security-Policy", "")
    assert "script-src 'self';" in csp and "unsafe" not in csp
    for d in ("default-src 'self'", "style-src 'self'", "img-src 'self' data:", "object-src 'none'", "base-uri 'self'",
              "form-action 'self'", "frame-ancestors 'none'",
              "connect-src 'self' https://od-insurance-production.up.railway.app http://localhost:5000 http://127.0.0.1:5000"):
        assert d in csp, d


def test_security_headers(client):
    r = client.get("/")
    assert r.headers.get("X-Frame-Options") == "DENY"
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert "camera=()" in r.headers.get("Permissions-Policy", "")
    assert "Strict-Transport-Security" not in r.headers
    r = client.get("/", headers={"X-Forwarded-Proto": "https"})
    assert r.headers.get("Strict-Transport-Security") == "max-age=31536000; includeSubDomains"
    assert r.headers.get("Access-Control-Allow-Origin") == "*"   # CORS kept as is (owner's choice)
    assert "Content-Security-Policy" in client.get("/api/status").headers


def test_no_inline_code_in_page():
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", HTML), "inline <script> block"
    assert "<style" not in HTML
    assert not re.search(r"\son[a-z]+\s*=\s*['\"]", ALL.replace("aria-controls=", "").replace("content=", "").replace("controls=", "")), "inline handler"
    assert not re.search(r"\sstyle\s*=\s*['\"]", HTML + JS), "style= attribute"


def test_no_third_party_scripts():
    srcs = re.findall(r"<script[^>]*\bsrc=\"([^\"]+)\"", HTML)
    assert srcs and all(not re.match(r"^(https?:)?//", s) for s in srcs), srcs
    assert not re.search(r"googletagmanager|gtag\(|cdn\.tailwindcss\.com|google-analytics", ALL)


@pytest.mark.parametrize("name,mime", [(n, m) for n, m in A.STATIC_FILES.items()])
def test_static_allowlist_served(client, name, mime):
    r = client.get("/static/" + name)
    assert r.status_code == 200
    assert mime.split("/")[1] in r.headers.get("Content-Type", "")
    assert r.data == (ROOT / "static" / name).read_bytes()


@pytest.mark.parametrize("bad", ["/static/../app.py", "/static/app.py", "/static/x.js", "/static/%2e%2e/owner_key.txt",
                                 "/app.py", "/owner_key.txt", "/discord_webhook.txt", "/tests/conftest.py"])
def test_nothing_else_served(client, bad):
    assert client.get(bad).status_code == 404


def test_favicon(client):
    for url in ("/favicon.ico", "/static/favicon.svg"):
        r = client.get(url)
        assert r.status_code == 200, url
        assert r.headers.get("Content-Type", "").startswith("image/svg+xml")
        assert r.data.startswith(b"<svg") and b"<script" not in r.data
        assert "Content-Security-Policy" in r.headers
    assert '<link rel="icon" href="static/favicon.svg" type="image/svg+xml">' in HTML


def test_healthz_is_trimmed(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "status": "ok"}


def test_saved_api_address_is_allowlisted():
    seg = JS[JS.index("function apiBaseCheck("):JS.index("const API_BASE_DEFAULT")]
    assert "apiBaseAllowed().includes(value)" in seg
    for origin in ("https://od-insurance-production.up.railway.app", "http://localhost:5000", "http://127.0.0.1:5000"):
        assert origin in seg


def test_key_inputs_hardened():
    keys = re.findall(r'<input id="api-key[^"]*"[^>]*>', HTML + JS)
    assert keys and all('autocomplete="off"' in k and 'type="password"' in k for k in keys), keys
