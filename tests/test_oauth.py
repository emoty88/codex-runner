import base64
import hashlib
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi.testclient import TestClient
from test_runner import HEADERS, settings

from codex_runner.api import create_app
from codex_runner.oauth import RunnerOAuth

BASE = "https://runner.example"
CALLBACK = "http://127.0.0.1:5000/callback"
VERIFIER = "a" * 64
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
)


def make_app(tmp_path):
    return create_app(
        settings(
            tmp_path,
            public_url=BASE,
            owner_email="OWNER@gmail.com",
            google_client_id="test-google-client",
            google_client_secret="test-google-secret",
        )
    )


def register(client):
    info = client.post(
        "/register",
        json={
            "client_name": "Test client <remote>",
            "scope": "mcp api",
            "redirect_uris": [CALLBACK],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert info.status_code == 201, info.text
    return info.json()["client_id"]


def begin(client, client_id, scope):
    resource = BASE + ("/mcp" if scope == "mcp" else "/v1")
    authorize = client.get(
        "/authorize",
        params={
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": CALLBACK,
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "state": "client-state",
            "scope": scope,
            "resource": resource,
        },
    )
    assert authorize.is_redirect, authorize.text
    assert urlsplit(authorize.headers["location"]).netloc == "runner.example", authorize.headers[
        "location"
    ]
    google = client.get(authorize.headers["location"])
    assert urlsplit(google.headers["location"]).hostname == "accounts.google.com"
    google_query = parse_qs(urlsplit(google.headers["location"]).query)
    assert google_query["scope"] == ["openid email"]
    return "/oauth/google/callback?" + urlencode(
        {"state": google_query["state"][0], "code": "stub"}
    )


def exchange(client, client_id, code, verifier=VERIFIER):
    return client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": verifier,
        },
    )


def approve(client, callback):
    consent = client.get(callback)
    assert consent.status_code == 200, consent.text
    assert "Test client &lt;remote&gt;" in consent.text
    ticket = re.search(r'name="ticket" value="([^"]+)"', consent.text)[1]
    response = client.post("/oauth/consent", data={"ticket": ticket, "decision": "approve"})
    assert response.status_code == 303, response.text
    result = parse_qs(urlsplit(response.headers["location"]).query)
    assert result["state"] == ["client-state"]
    assert client.get(callback).status_code == 400
    return result["code"][0]


async def verified_owner(self, code, login):
    return {
        "nonce": login.nonce,
        "email": "owner@gmail.com",
        "email_verified": True,
        "sub": "owner-account-id",
    }


def test_mcp_and_api_oauth_flow_and_revocation(tmp_path, monkeypatch):
    monkeypatch.setattr(RunnerOAuth, "google_identity", verified_owner)
    with TestClient(make_app(tmp_path), base_url=BASE, follow_redirects=False) as client:
        mcp_headers = {"Accept": "application/json, text/event-stream"}
        assert client.post("/mcp", headers=mcp_headers, json={}).status_code == 401
        operator_tools = client.post(
            "/mcp",
            headers=mcp_headers | HEADERS,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert operator_tools.status_code == 200, operator_tools.text
        assert (
            client.get("/.well-known/oauth-protected-resource/mcp").json()["resource"]
            == BASE + "/mcp"
        )
        assert (
            client.get("/.well-known/oauth-protected-resource/v1").json()["resource"]
            == BASE + "/v1"
        )
        client_id = register(client)
        code = approve(client, begin(client, client_id, "api"))
        assert exchange(client, client_id, code, "b" * 64).status_code == 400
        result = exchange(client, client_id, code)
        assert result.status_code == 200, result.text
        api_tokens = result.json()
        assert exchange(client, client_id, code).status_code == 400
        api_auth = {"Authorization": "Bearer " + api_tokens["access_token"]}
        project = client.post("/v1/projects", headers=api_auth, json={"name": "OAuth project"})
        assert project.status_code == 201, project.text
        assert client.post("/mcp", headers=mcp_headers | api_auth, json={}).status_code == 401
        assert client.get("/v1/oauth/grants", headers=api_auth).status_code == 401

        code = approve(client, begin(client, client_id, "mcp"))
        result = exchange(client, client_id, code)
        assert result.status_code == 200, result.text
        mcp_auth = {"Authorization": "Bearer " + result.json()["access_token"]}
        assert client.get("/v1/projects", headers=mcp_auth).status_code == 401
        tools = client.post(
            "/mcp",
            headers=mcp_headers | mcp_auth,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/list",
            },
        )
        assert tools.status_code == 200, tools.text
        assert "execute_prompt" in {tool["name"] for tool in tools.json()["result"]["tools"]}
        run = client.post(
            "/mcp",
            headers=mcp_headers | mcp_auth,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "execute_prompt",
                    "arguments": {
                        "project_id": project.json()["id"],
                        "options": {"prompt": "OAuth smoke"},
                    },
                },
            },
        )
        assert run.status_code == 200, run.text
        assert run.json()["result"]["structuredContent"]["id"]
        assert client.get("/v1/projects", headers=HEADERS).status_code == 200

        refresh = {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": api_tokens["refresh_token"],
        }
        refreshed = client.post("/token", data=refresh)
        assert refreshed.status_code == 200, refreshed.text
        assert client.post("/token", data=refresh).status_code == 400
        assert client.get("/v1/projects", headers=api_auth).status_code == 401
        api_grant = next(
            item["id"]
            for item in client.get("/v1/oauth/grants", headers=HEADERS).json()
            if item["scope"] == ["api"]
        )
        assert client.delete(f"/v1/oauth/grants/{api_grant}", headers=HEADERS).status_code == 204
        new_auth = {"Authorization": "Bearer " + refreshed.json()["access_token"]}
        assert client.get("/v1/projects", headers=new_auth).status_code == 401


def test_oauth_requires_browser_cookie_and_bound_google_account(tmp_path, monkeypatch):
    monkeypatch.setattr(RunnerOAuth, "google_identity", verified_owner)
    with TestClient(make_app(tmp_path), base_url=BASE, follow_redirects=False) as client:
        client_id = register(client)
        callback = begin(client, client_id, "api")
        assert client.get(callback, headers={"cookie": "other=value"}).status_code == 400
        approve(client, callback)

        async def different_subject(self, code, login):
            return dict(await verified_owner(self, code, login), sub="different-account")

        monkeypatch.setattr(RunnerOAuth, "google_identity", different_subject)
        assert client.get(begin(client, client_id, "api")).status_code == 403


def test_api_oauth_grant_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(RunnerOAuth, "google_identity", verified_owner)
    with TestClient(make_app(tmp_path), base_url=BASE, follow_redirects=False) as client:
        client_id = register(client)
        code = approve(client, begin(client, client_id, "api"))
        result = exchange(client, client_id, code)
        assert result.status_code == 200, result.text
        token = result.json()["access_token"]
    with TestClient(make_app(tmp_path), base_url=BASE, follow_redirects=False) as client:
        assert client.get("/v1/projects", headers={"Authorization": "Bearer " + token}).is_success
        assert len(client.get("/v1/oauth/grants", headers=HEADERS).json()) == 1
