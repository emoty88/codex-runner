import logging

from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from google.auth.exceptions import GoogleAuthError
from httpx import HTTPError

from .oauth import COOKIE, LOGIN_AGE, GoogleLogin, consent_html, digest, same_cookie

log = logging.getLogger(__name__)
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
}


def with_cookie(response, ticket):
    response.set_cookie(
        COOKIE, ticket, max_age=LOGIN_AGE, secure=True, httponly=True, samesite="lax"
    )
    return response


def mount_login(app, oauth):
    @app.get("/oauth/login", include_in_schema=False)
    def google_login(ticket: str):
        result = oauth.google_redirect(ticket)
        if result is None:
            raise HTTPException(400, "This sign-in link expired. Reconnect from your client.")
        destination, state = result
        return with_cookie(RedirectResponse(destination, headers=HEADERS), state)

    @app.get("/oauth/google/callback", include_in_schema=False)
    async def google_callback(request: Request, state: str = "", code: str = ""):
        if not same_cookie(request, state):
            raise HTTPException(400, "This sign-in session expired. Reconnect from your client.")
        login = oauth.take("google", digest(state), GoogleLogin)
        if login is None or not code:
            raise HTTPException(400, "Google sign-in did not complete. Reconnect from your client.")
        try:
            claims = await oauth.google_identity(code, login)
        except (GoogleAuthError, HTTPError, KeyError, ValueError):
            log.warning("Could not verify Google sign-in")
            raise HTTPException(502, "Could not verify Google sign-in") from None
        subject = oauth.check_owner(claims, login.nonce)
        if subject is None:
            raise HTTPException(403, "Sign in with the configured Google owner account")
        client = await oauth.get_client(login.client_id)
        if client is None:
            raise HTTPException(400, "The requesting client is no longer registered")
        ticket = oauth.save_consent(login, subject)
        return with_cookie(
            HTMLResponse(consent_html(client, ticket, login), headers=HEADERS), ticket
        )

    @app.post("/oauth/consent", include_in_schema=False)
    def consent(request: Request, ticket: str = Form(), decision: str = Form()):
        if decision not in {"approve", "deny"} or not same_cookie(request, ticket):
            raise HTTPException(400, "Invalid or expired consent request")
        destination = oauth.consent_destination(ticket, decision == "approve")
        if destination is None:
            raise HTTPException(400, "This consent request expired. Reconnect from your client.")
        response = RedirectResponse(destination, status_code=303, headers=HEADERS)
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
        return response
