import base64
import hashlib
import re
import json
import threading
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import uvicorn
from conftest import WEB, laptop

BASE, PASSWORD = f"http://localhost:{WEB}", "correct-horse-battery"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture(scope="module")
def web():
    from chronicle.server import app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=WEB, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    yield httpx.Client(base_url=BASE, timeout=30)
    server.should_exit = True


def register(web, uri=CALLBACK):
    return web.post("/register", json={"client_name": "Claude", "redirect_uris": [uri], "grant_types": ["authorization_code", "refresh_token"],
                                       "response_types": ["code"], "token_endpoint_auth_method": "none"})


def connect(web):
    client = register(web).raise_for_status().json()["client_id"]
    verifier = "v" * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    r = web.get("/authorize", params={"client_id": client, "redirect_uri": CALLBACK, "response_type": "code", "code_challenge": challenge,
                                      "code_challenge_method": "S256", "state": "s1", "resource": f"{BASE}/mcp"})
    page = r.headers["location"]
    assert "Let Claude read" in web.get(page).text
    assert web.post(page, data={"password": "wrong"}).status_code == 401
    r = web.post(page, data={"password": PASSWORD})
    back = r.headers["location"]
    q = parse_qs(urlparse(back).query)
    assert back.startswith(CALLBACK) and q["state"] == ["s1"]
    form = {"grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": CALLBACK, "client_id": client, "code_verifier": verifier}
    return client, form


def call(web, token, method, params=None):
    r = web.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                 headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"})
    return r


def test_an_assistant_can_connect_and_work(web):
    assert web.post("/mcp", json={}).status_code == 401
    meta = web.get("/.well-known/oauth-protected-resource/mcp").json()
    assert meta["resource"] == f"{BASE}/mcp"
    server = web.get("/.well-known/oauth-authorization-server").json()
    assert server["registration_endpoint"] == f"{BASE}/register" and "S256" in server["code_challenge_methods_supported"]
    client, form = connect(web)
    assert web.post("/token", data={**form, "code_verifier": "x" * 64}).status_code == 400
    client, form = connect(web)
    tokens = web.post("/token", data=form).raise_for_status().json()
    assert web.post("/token", data=form).status_code == 400  # a code works once
    a = tokens["access_token"]
    init = call(web, a, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    assert init.status_code == 200 and "Apple Reminders" in init.json()["result"]["instructions"]
    assert len(call(web, a, "tools/list").json()["result"]["tools"]) == 30
    r = call(web, a, "tools/call", {"name": "add_reminders", "arguments": {"reminders": [{"title": "From an assistant", "due": "2027-01-04T09:00"}]}}).json()["result"]
    assert not r.get("isError")
    found = json.loads(call(web, a, "tools/call", {"name": "find", "arguments": {"text": "from an assistant"}}).json()["result"]["content"][0]["text"])
    assert found["tasks"][0]["title"] == "From an assistant"
    bad = call(web, a, "tools/call", {"name": "update_reminder", "arguments": {"id": "nope", "title": "x"}}).json()["result"]
    assert bad["isError"] and "No reminder with the id" in bad["content"][0]["text"]
    new = web.post("/token", data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": client}).raise_for_status().json()
    assert call(web, new["access_token"], "tools/list").status_code == 200
    assert web.post("/token", data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": client}).status_code == 400


def test_only_allowed_assistants_can_receive_a_sign_in(web):
    assert register(web, "https://evil.example/cb").status_code == 400
    assert register(web, "https://claude.ai.evil.example/api/mcp/auth_callback").status_code == 400
    assert register(web, "http://localhost:4000/callback").status_code == 201
    assert register(web, "https://chatgpt.com/connector/oauth/abc_1-2").status_code == 201
    assert register(web, "https://chatgpt.com/connector_platform_oauth_redirect").status_code == 201
    for bad in ("https://chatgpt.com/connector/oauth/../../evil", "https://chatgpt.com/connector/oauth/a?next=https://evil.example", "https://chatgpt.com.evil.example/connector/oauth/a",
                "https://claude.ai@evil.example/api/mcp/auth_callback", "http://localhost.evil.example/cb", "http://chatgpt.com/connector/oauth/a"):
        assert register(web, bad).status_code == 400, bad
    # Of several addresses only the allowed ones are kept
    r = web.post("/register", json={"client_name": "Claude", "redirect_uris": ["https://evil.example/cb", "http://127.0.0.1:33418/"], "token_endpoint_auth_method": "none"})
    assert r.status_code == 201 and r.json()["redirect_uris"] == ["http://127.0.0.1:33418/"]


def test_another_assistant_can_be_allowed(web):
    from chronicle.auth import allow_app
    from chronicle.config import UserError
    allow_app("Helper", "https://helper.example/oauth/callback")
    assert register(web, "https://helper.example/oauth/callback").status_code == 201
    assert register(web, "https://helper.example/oauth/callback2").status_code == 400
    for name, address in (("X", "http://helper.example/cb"), ("X", "helper.example"), ("", "https://helper.example/x"), ("X", "javascript:alert(1)")):
        with pytest.raises(UserError):
            allow_app(name, address)


def test_page_needs_sign_in(web):
    c = httpx.Client(base_url=BASE, timeout=30)
    assert c.get("/").headers["location"] == "/login"
    assert c.post("/api/agenda", headers={"X-Chronicle": "1"}, json={}).status_code == 401
    assert c.post("/login", data={"password": "no"}).status_code == 401
    assert c.post("/login", data={"password": PASSWORD}).status_code == 303
    assert c.post("/api/agenda", json={}).status_code == 401  # without the page's own header
    assert c.post("/api/agenda", headers={"X-Chronicle": "1"}, json={}).status_code == 200
    page = c.get("/")
    nonce = re.search('data-nonce="([^"]{20,})"', page.text)[1]
    policy = page.headers["content-security-policy"]
    assert f"'nonce-{nonce}'" in policy and "unsafe" not in policy and nonce not in c.get("/").text  # styles only, and new each time
    editor = re.search('data-editor="([0-9a-f]+)"', page.text)[1]
    assert "immutable" in c.get(f"/static/editor.js?v={editor}").headers["cache-control"] and c.get("/static/editor.js?v=x").headers["cache-control"] == "no-cache"
    assert c.post("/logout").status_code == 303
    c2 = httpx.Client(base_url=BASE, cookies=c.cookies)
    assert c2.post("/api/agenda", headers={"X-Chronicle": "1"}, json={}).status_code == 401


def test_other_host_names_are_refused(web):
    _, form = connect(web)
    a = web.post("/token", data=form).json()["access_token"]
    r = web.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"Host": "evil.example", "Authorization": f"Bearer {a}", "Accept": "application/json, text/event-stream"})
    assert r.status_code == 421
