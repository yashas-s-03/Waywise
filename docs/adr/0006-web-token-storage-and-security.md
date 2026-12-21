# ADR 0006: Web token storage and security posture

- Status: Accepted
- Date: 2026-12-21

## Context

The web app authenticates anonymous users against the FastAPI backend with
short-lived JWTs (`JWT_EXPIRE_MINUTES`, default 30) and refresh grace
(`JWT_REFRESH_GRACE_MINUTES`, 24 hours). Tokens must not be lost on a page
reload, but storing bearer credentials in browser storage exposes them to any
script running on the same origin. The API is on a separate origin and uses
`Authorization: Bearer` headers, not cookies.

## Decision

- **Token storage:** `AuthManager` keeps the bearer token in memory as the
  primary copy. `sessionStorage` (`waywise.auth.token`) is a reload fallback
  only; it is validated for `sub`/`exp` before use, malformed values are
  cleared, and storage failures are ignored so memory remains authoritative.
  `localStorage` is never used.
- **Tradeoff:** both memory and `sessionStorage` are readable by same-origin
  XSS. Memory alone would drop the session on every reload; `sessionStorage`
  survives reloads within one tab but is not shared across tabs and is cleared
  when the tab closes. This bounds persistence compared with `localStorage`,
  which would keep tokens across restarts and tabs, but it does not eliminate
  XSS risk.
- **Lifecycle:** the client authenticates anonymously on first use, refreshes
  proactively about 5 minutes before `exp`, and retries exactly once after a
  401 with a forced refresh. Tokens are never logged to the console.
- **API configuration:** the API base URL comes only from
  `NEXT_PUBLIC_API_URL` (no hard-coded fallback); the WebSocket URL is derived
  from it. No third-party API keys or backend secrets are exposed to the
  browser bundle.
- **Fetch/errors:** requests use the generated OpenAPI contract types.
  Backend `{code, message}` errors and HTTP status fallbacks map to a typed
  `ApiError`; unknown or malformed error shapes become safe generic messages.
- **Invite tokens:** `GET /invites/{token}/public` keeps tokens out of API
  authorization headers, and `/join/[token]` is served with
  `Referrer-Policy: no-referrer`. After a successful join the client calls
  `router.replace("/s/{id}")` so the invite token is removed from the address
  and history entry.
- **Headers:** `next.config.mjs` sets a CSP (allowing only the configured API
  origin and its WebSocket scheme), `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, and `Permissions-Policy`. The CSP currently allows
  `'unsafe-inline'` for scripts and styles because Next.js injects inline
  hydration/bootstrap markup; `'unsafe-eval'` is added only in development.

## Alternatives considered

- **`localStorage`:** rejected. It persists tokens across browser restarts and
  tabs, increasing the window and blast radius of token theft, while still not
  protecting against same-origin XSS.
- **Memory only:** rejected as the sole mechanism because every reload would
  require a fresh anonymous identity, losing the host or guest role binding
  in the current session.
- **HttpOnly cookies:** rejected for this phase. The API uses bearer tokens
  and cross-origin fetch; moving to cookies would require backend session
  cookie auth, CORS credential handling, and CSRF protection.
- **Third-party auth provider:** rejected by the project stack (anonymous auth
  is implemented by the API).

## Consequences

- Reloads in the same tab usually keep the identity; a new tab starts a new
  anonymous user unless the user has another way to authenticate.
- Same-origin XSS can still steal a token until it expires or the absolute
  auth cap (`JWT_AUTH_MAX_MINUTES`) is reached. Mitigations are CSP, no
  third-party scripts, no secrets in the bundle, short token lifetimes, and
  keeping tokens out of logs and URLs where possible.
- The join flow relies on replacing the history entry to remove the invite
  token; `Referrer-Policy: no-referrer` limits leakage to other origins while
  the token is still in the URL.
