import base64
import hashlib
import hmac
import json
import time
from html import escape
from secrets import token_urlsafe
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .operator_token import operator_token_matches
from .operator_token import token_digest as digest
from .store import Store

ACCESS_AGE = 3600
REFRESH_AGE = 30 * 86400
LOGIN_AGE = 600
COOKIE = "__Host-runner-oauth"
GOOGLE_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"


class GoogleLogin(BaseModel):
    client_id: str
    params: AuthorizationParams
    nonce: str
    verifier: str


class Consent(BaseModel):
    login: GoogleLogin
    subject: str


class RunnerOAuth:
    def __init__(self, settings, store: Store):
        self.settings = settings
        self.store = store
        self.issuer = str(settings.public_url).rstrip("/")
        self.mcp_resource = f"{self.issuer}/mcp"
        self.api_resource = f"{self.issuer}/v1"
        self.resources = {self.mcp_resource: "mcp", self.api_resource: "api"}
        self.owner_email = settings.owner_email
        self.callback = f"{self.issuer}/oauth/google/callback"

    def initialize(self):
        with self.store.connection(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS oauth_records (
                kind TEXT NOT NULL, key TEXT NOT NULL, payload TEXT NOT NULL, expires REAL,
                grant_id TEXT, PRIMARY KEY(kind, key)
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS oauth_expires ON oauth_records(expires)")
            db.execute("CREATE INDEX IF NOT EXISTS oauth_grants ON oauth_records(grant_id)")

    @staticmethod
    def put(db, kind, key, value, expires=None, grant_id=None):
        db.execute(
            "INSERT INTO oauth_records VALUES (?, ?, ?, ?, ?)",
            (kind, key, value.model_dump_json(), expires, grant_id),
        )

    @staticmethod
    def get(db, kind, key):
        return db.execute(
            """SELECT * FROM oauth_records WHERE kind = ? AND key = ?
               AND (expires IS NULL OR expires > ?)""",
            (kind, key, time.time()),
        ).fetchone()

    @staticmethod
    def delete(db, kind, key):
        db.execute("DELETE FROM oauth_records WHERE kind = ? AND key = ?", (kind, key))

    def take(self, kind, key, model):
        with self.store.connection(write=True) as db:
            row = self.get(db, kind, key)
            if row is None:
                return None
            self.delete(db, kind, key)
        return model.model_validate_json(row["payload"])

    async def get_client(self, client_id):
        with self.store.connection() as db:
            row = self.get(db, "client", client_id)
        if row:
            return OAuthClientInformationFull.model_validate_json(row["payload"])
        return None

    async def register_client(self, client_info):
        for uri in client_info.redirect_uris or []:
            parsed = urlsplit(str(uri))
            loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            valid_scheme = parsed.scheme == "https" or (loopback and parsed.scheme == "http")
            reserved = {"code", "state", "error", "error_description"}
            if (
                not parsed.hostname
                or not valid_scheme
                or parsed.fragment
                or parsed.username
                or parsed.password
                or reserved & set(parse_qs(parsed.query))
            ):
                raise RegistrationError("invalid_redirect_uri", "Use HTTPS or a loopback redirect")
        with self.store.connection(write=True) as db:
            self.put(db, "client", client_info.client_id, client_info)

    async def authorize(self, client, params):
        scopes = params.scopes or []
        resource = params.resource
        if resource is None:
            resource = self.api_resource if scopes == ["api"] else self.mcp_resource
        expected_scope = self.resources.get(resource)
        if (
            expected_scope is None
            or expected_scope not in (client.scope or "").split()
            or (scopes and scopes != [expected_scope])
        ):
            raise AuthorizeError("invalid_scope", "Request the scope for the selected resource")
        if len(params.code_challenge) != 43 or any(
            char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
            for char in params.code_challenge
        ):
            raise AuthorizeError("invalid_request", "An S256 PKCE challenge is required")
        params = params.model_copy(update={"resource": resource, "scopes": [expected_scope]})
        ticket = token_urlsafe(32)
        login = GoogleLogin(
            client_id=client.client_id,
            params=params,
            nonce=token_urlsafe(32),
            verifier=token_urlsafe(48),
        )
        with self.store.connection(write=True) as db:
            db.execute("DELETE FROM oauth_records WHERE expires <= ?", (time.time(),))
            self.put(db, "start", digest(ticket), login, time.time() + LOGIN_AGE)
        return f"{self.issuer}/oauth/login?{urlencode({'ticket': ticket})}"

    def google_redirect(self, ticket):
        login = self.take("start", digest(ticket), GoogleLogin)
        if login is None:
            return None
        state = token_urlsafe(32)
        with self.store.connection(write=True) as db:
            self.put(db, "google", digest(state), login, time.time() + LOGIN_AGE)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(login.verifier.encode()).digest())
        query = urlencode(
            {
                "client_id": self.settings.google_client_id,
                "redirect_uri": self.callback,
                "response_type": "code",
                "scope": "openid email",
                "state": state,
                "nonce": login.nonce,
                "code_challenge": challenge.decode().rstrip("="),
                "code_challenge_method": "S256",
                "prompt": "select_account",
            }
        )
        return f"{GOOGLE_AUTHORIZE}?{query}", state

    async def google_identity(self, code, login):
        async with httpx.AsyncClient(timeout=10) as client:
            reply = await client.post(
                GOOGLE_TOKEN,
                data={
                    "code": code,
                    "client_id": self.settings.google_client_id,
                    "client_secret": self.settings.google_client_secret.get_secret_value(),
                    "redirect_uri": self.callback,
                    "grant_type": "authorization_code",
                    "code_verifier": login.verifier,
                },
            )
            reply.raise_for_status()
        transport = GoogleRequest()

        def verify():
            def bounded_request(*args, **kwargs):
                kwargs["timeout"] = 10
                return transport(*args, **kwargs)

            try:
                return id_token.verify_oauth2_token(
                    reply.json()["id_token"], bounded_request, self.settings.google_client_id
                )
            finally:
                transport.session.close()

        return await run_in_threadpool(verify)

    def check_owner(self, claims, nonce):
        email = claims.get("email")
        subject = claims.get("sub")
        if (
            claims.get("nonce") != nonce
            or claims.get("email_verified") is not True
            or not isinstance(email, str)
            or not (email.casefold().endswith("@gmail.com") or claims.get("hd"))
            or email.casefold() != self.owner_email
            or not isinstance(subject, str)
            or not subject
        ):
            return None
        with self.store.connection() as db:
            row = self.get(db, "owner", self.owner_email)
            if row is not None and json.loads(row["payload"])["subject"] != subject:
                return None
        return subject

    def save_consent(self, login, subject):
        ticket = token_urlsafe(32)
        with self.store.connection(write=True) as db:
            self.put(
                db,
                "consent",
                digest(ticket),
                Consent(login=login, subject=subject),
                time.time() + LOGIN_AGE,
            )
        return ticket

    def consent_destination(self, ticket, approve):
        consent = self.take("consent", digest(ticket), Consent)
        if consent is None:
            return None
        params = consent.login.params
        redirect = str(params.redirect_uri)
        if not approve:
            return construct_redirect_uri(redirect, error="access_denied", state=params.state)
        code = token_urlsafe(32)
        expires = time.time() + 120
        authorization = AuthorizationCode(
            code=digest(code),
            client_id=consent.login.client_id,
            scopes=params.scopes,
            expires_at=expires,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            subject=consent.subject,
        )
        with self.store.connection(write=True) as db:
            owner = self.get(db, "owner", self.owner_email)
            if owner is None:
                db.execute(
                    "INSERT INTO oauth_records(kind, key, payload) VALUES ('owner', ?, ?)",
                    (self.owner_email, json.dumps({"subject": consent.subject})),
                )
            elif json.loads(owner["payload"])["subject"] != consent.subject:
                return construct_redirect_uri(redirect, error="access_denied", state=params.state)
            self.put(db, "code", digest(code), authorization, expires)
        return construct_redirect_uri(redirect, code=code, state=params.state)

    def load_credential(self, kind, raw, model):
        if len(raw) > 256:
            return None
        with self.store.connection() as db:
            row = self.get(db, kind, digest(raw))
            owner = self.get(db, "owner", self.owner_email)
        if row and owner:
            credential = model.model_validate_json(row["payload"])
            if credential.subject == json.loads(owner["payload"])["subject"]:
                return credential
        return None

    async def load_authorization_code(self, client, authorization_code):
        return self.load_credential("code", authorization_code, AuthorizationCode)

    async def load_refresh_token(self, client, refresh_token):
        return self.load_credential("refresh", refresh_token, RefreshToken)

    async def load_access_token(self, token):
        if operator_token_matches(token, self.settings.token_sha256):
            return AccessToken(
                token=digest(token),
                client_id="operator",
                scopes=["mcp"],
                resource=self.mcp_resource,
            )
        return self.load_credential("access", token, AccessToken)

    def issue(self, db, source, scopes, grant_id, refresh_expiry):
        access, refresh = token_urlsafe(32), token_urlsafe(32)
        fields = {
            "client_id": source.client_id,
            "scopes": scopes,
            "resource": source.resource,
            "subject": source.subject,
        }
        now = int(time.time())
        expiry = min(now + ACCESS_AGE, refresh_expiry)
        access_record = AccessToken(token=digest(access), expires_at=expiry, **fields)
        refresh_record = RefreshToken(token=digest(refresh), expires_at=refresh_expiry, **fields)
        self.put(db, "access", access_record.token, access_record, expiry, grant_id)
        self.put(db, "refresh", refresh_record.token, refresh_record, refresh_expiry, grant_id)
        return OAuthToken(
            access_token=access,
            refresh_token=refresh,
            expires_in=expiry - now,
            scope=" ".join(scopes),
        )

    async def exchange_authorization_code(self, client, authorization_code):
        with self.store.connection(write=True) as db:
            if (
                client.client_id != authorization_code.client_id
                or self.get(db, "code", authorization_code.code) is None
            ):
                raise TokenError("invalid_grant")
            self.delete(db, "code", authorization_code.code)
            return self.issue(
                db,
                authorization_code,
                authorization_code.scopes,
                token_urlsafe(24),
                int(time.time()) + REFRESH_AGE,
            )

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        with self.store.connection(write=True) as db:
            row = self.get(db, "refresh", refresh_token.token)
            if row is None or client.client_id != refresh_token.client_id:
                raise TokenError("invalid_grant")
            self.disconnect(db, row["grant_id"])
            return self.issue(db, refresh_token, scopes, row["grant_id"], refresh_token.expires_at)

    async def revoke_token(self, token):
        kind = "access" if isinstance(token, AccessToken) else "refresh"
        with self.store.connection(write=True) as db:
            row = self.get(db, kind, token.token)
            if row is not None:
                self.disconnect(db, row["grant_id"])

    @staticmethod
    def disconnect(db, grant_id):
        db.execute("DELETE FROM oauth_records WHERE grant_id = ?", (grant_id,))

    def grants(self):
        with self.store.connection() as db:
            rows = db.execute(
                """SELECT grant_id, payload FROM oauth_records
                   WHERE kind = 'refresh' AND expires > ? ORDER BY expires DESC""",
                (time.time(),),
            )
            result = []
            for row in rows:
                token = RefreshToken.model_validate_json(row["payload"])
                client = self.get(db, "client", token.client_id)
                name = OAuthClientInformationFull.model_validate_json(client["payload"]).client_name
                result.append(
                    {
                        "id": row["grant_id"],
                        "client_name": name,
                        "scope": token.scopes,
                        "expires_at": token.expires_at,
                    }
                )
            return result

    def revoke_grant(self, grant_id):
        with self.store.connection(write=True) as db:
            self.disconnect(db, grant_id)


def same_cookie(request, value):
    return bool(
        value and hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), value.encode())
    )


def consent_html(client, consent_ticket, login):
    scope = login.params.scopes[0]
    destination = urlsplit(str(login.params.redirect_uri)).netloc
    description = (
        "Manage this runner through MCP"
        if scope == "mcp"
        else "Manage this runner through its REST API"
    )
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Authorize Codex Runner access</title>
<style>
body {{font-family:system-ui,sans-serif;background:#f5f7fa;color:#151d2b;margin:0;padding:3rem 1rem}}
main {{max-width:34rem;margin:auto;background:white;border:1px solid #dfe5ee;border-radius:14px;padding:2rem}}
p {{line-height:1.55;overflow-wrap:anywhere}}
button {{font:inherit;padding:.65rem 1rem;margin-right:.5rem;border:1px solid #becadd;border-radius:8px;cursor:pointer}}
button[value=approve] {{background:#194caa;color:white;border-color:#194caa}}
</style>
<main><h1>Authorize Codex Runner access</h1>
<p><strong>{escape(client.client_name or "Unnamed client")}</strong> is requesting permission to
{escape(description.lower())}. This includes creating and running tasks and reading results.</p>
<p>Return to <strong>{escape(destination)}</strong> after this decision.</p>
<form action="/oauth/consent" method="post">
<input type="hidden" name="ticket" value="{escape(consent_ticket)}">
<button name="decision" value="approve">Authorize</button>
<button name="decision" value="deny">Deny</button>
</form></main></html>"""
