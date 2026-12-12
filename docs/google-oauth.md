# Optional Google sign-in

Google sign-in is optional. To enable it, configure these settings on the same runner
service used by the REST API (in the private Compose `.env` file or in your deployment
settings):

| Setting | Example or source |
| --- | --- |
| `RUNNER_PUBLIC_URL` | `https://runner.example.com` |
| `RUNNER_OWNER_EMAIL` | The exact Gmail or Google Workspace address authorized to own this installation |
| `RUNNER_GOOGLE_CLIENT_ID` | The client ID of a Google OAuth **Web application** |
| `RUNNER_GOOGLE_CLIENT_SECRET` | The Web application secret, stored privately on the server |

Configure the Google OAuth consent screen and register the exact authorized redirect URI
`https://runner.example.com/oauth/google/callback`. If Google Cloud limits the OAuth app
to test users, add the owner address there. Serve the runner behind HTTPS and forward
the public Host header. Preserve the `/.well-known`, `/oauth`, `/mcp`, `/v1`,
`/authorize`, `/register`, `/token`, and `/revoke` paths. Keep OAuth callback and sign-in
query strings out of proxy access logs. Apply your normal public endpoint request limits,
including on dynamic client registration.

Enter `https://runner.example.com/mcp` in an MCP client that supports Streamable HTTP
and OAuth Dynamic Client Registration. The client opens a browser. Sign in with the
configured Google account and check the client name and return host before authorizing it.
The runner remembers the Google account's subject ID on first approval. Google only
provides identity information. Inbox access and the Codex CLI login required for live jobs
are separate.

REST API clients can use the same browser flow. Discover the authorization server through
`GET /.well-known/oauth-protected-resource/v1`. Register the client at `POST /register`
with its exact redirect URI, `scope: "api"`, and the `authorization_code` and
`refresh_token` grant types. A native public client uses
`token_endpoint_auth_method: "none"`. Request `scope=api` and
`resource=https://runner.example.com/v1` using Authorization Code with S256 PKCE,
then send the resulting access token as an Authorization bearer token. A grant authorizes
one resource. The `mcp` scope is for MCP tools and `api` is for the management API.
Access tokens last up to one hour, and refresh tokens rotate within a 30-day grant.

The operator bearer token works for MCP, the REST API, and authorization administration.
Use it with `GET /v1/oauth/grants` and `DELETE /v1/oauth/grants/{id}` to list and disconnect
clients. OAuth clients can also use the standard revocation endpoint at `POST /revoke`.

Compatibility to verify includes Codex, Claude, Cursor, and other remote clients against
a live Google deployment. Clients that require Client ID Metadata Documents, a custom
callback scheme, or a local stdio server may need additional support.
