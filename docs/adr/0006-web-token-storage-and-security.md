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
  primary copy. `localStorage` (`waywise.auth.token`) is a shared reload and
  restart fallback; it is accepted only when `sub`/`exp`/`auth_time` are
  present and `auth_time` is within the 24-hour cap (see the accepted addendum
  below). Malformed or missing-claim entries and entries older than the cap are
  cleared and replaced by a fresh anonymous identity; expired tokens are
  refreshed when possible and cleared on refresh rejection. Storage failures
  are ignored so memory remains authoritative. The last valid session id is
  stored separately (`waywise.lastSessionId`) to offer a return link on the
  landing page. (This section originally specified `sessionStorage`; the
  accepted addendum supersedes that choice.)
- **Tradeoff:** both memory and `localStorage` are readable by same-origin
  XSS. Memory alone would drop the session on every reload; `localStorage`
  survives reloads, new tabs, and browser restarts but exposes the token to
  every tab in the browser profile until it expires or the 24-hour `auth_time`
  cap is reached. The cap bounds client-side persistence, but it does not
  eliminate XSS risk.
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

- **`localStorage`:** originally rejected because it persists tokens across
  browser restarts and tabs, increasing the window and blast radius of token
  theft while still not protecting against same-origin XSS. Accepted later as
  Option 1 in the addendum, with a 24-hour `auth_time` cap, cleanup on refresh
  errors, and an explicit shared-profile warning.
- **Memory only:** rejected as the sole mechanism because every reload would
  require a fresh anonymous identity, losing the host or guest role binding
  in the current session.
- **HttpOnly cookies:** rejected for this phase. The API uses bearer tokens
  and cross-origin fetch; moving to cookies would require backend session
  cookie auth, CORS credential handling, and CSRF protection.
- **Third-party auth provider:** rejected by the project stack (anonymous auth
  is implemented by the API).

## Consequences

- Reloads, new tabs, and browser restarts within the same browser profile keep
  the identity until the 24-hour `auth_time` cap, sign-out via "Sign out on
  this device", or a refresh rejection. Tabs and windows in one profile share one anonymous
  identity and one last-session pointer, so host/guest demos and manual tests
  must use separate browser profiles or a private window rather than two tabs.
- Same-origin XSS can still steal a token until it expires or the absolute
  auth cap (`JWT_AUTH_MAX_MINUTES`) is reached. Mitigations are CSP, no
  third-party scripts, no secrets in the bundle, short token lifetimes, the
  24-hour persisted-storage cap, and keeping tokens out of logs and URLs where
  possible.
- The join flow relies on replacing the history entry to remove the invite
  token; `Referrer-Policy: no-referrer` limits leakage to other origins while
  the token is still in the URL. Re-opening a claimed invite as an existing
  member redirects to the session without calling join.

## Addendum (2026-12-21): Identity persistence analysis

- Status: Accepted (Option 1: `localStorage` fallback capped at 24 hours from
  `auth_time`), implemented 2026-12-21.

### Accepted implementation and consequences

- **Storage lifecycle:** memory remains the primary token copy;
  `localStorage` (`waywise.auth.token`) is a fallback shared across tabs and
  browser restarts. On load, a stored token is rejected and deleted when
  `sub`/`exp` is missing, `auth_time` is missing, or `auth_time` is more than
  24 hours old; the next request authenticates as a new anonymous user.
- **Refresh cleanup:** stored tokens are deleted on refresh failures
  `auth_max_exceeded`, `unknown_user`, and `invalid_signature` (and the
  existing 401/expiry handling).
- **Sign out on this device:** the session shell exposes a visible "Sign out
  on this device" action with a warning that the device cannot get back into
  the session afterwards; it clears the stored token and last-session id and
  returns to `/`. This is client-side only; the server-side token remains
  valid until its `exp` / absolute auth cap because there is no revocation
  list.
- **Last-session pointer:** `waywise.lastSessionId` is saved when a member
  opens or joins a session. The landing page calls `GET /sessions/{id}` and
  shows "Return to your session" on 200, clearing the pointer on 403/404.
- **Cross-tab / shared-profile consequences:** every tab and window in the
  same browser profile shares the same anonymous identity and last-session
  pointer. Opening a host session and a guest invite in the same profile will
  collide (the guest join sees the host identity, and role checks use the
  shared token). Demos and manual tests must use separate browser profiles or
  a private window; automated e2e uses separate browser contexts. Browser
  restarts within 24 hours retain the identity; wiping site data or pressing
  "Sign out on this device" starts fresh. The token is readable by any same-origin
  script in any tab for up to the 24-hour cap; CSP/no-third-party-scripts
  remain the primary mitigations.
- **Join idempotency:** `POST /sessions/{id}/join` by the same guest with the
  same claimed invite returns the same 200 session body without adding another
  audit event or re-claiming; other users still receive 400. The join page
  checks membership first and uses `router.replace` to `/s/{id}` for existing
  members, preserving invite-token removal from the URL/history.

### Original analysis (before the decision)

#### Observed behavior

Method: temporary Playwright (Chromium 1.66.1) checks against the built web app
and local API, using a fresh browser context per role, a persistent browser
profile for close/reopen, and Pixel 5 device emulation for app switching.
Observed sessionStorage in the joining tab contained only
`waywise.auth.token`; localStorage was empty throughout.

| Scenario | Host | Guest |
| --- | --- | --- |
| Reload in the same tab | Role retained (same `sub`, host UI) | Role retained (same `sub`, guest UI) |
| Same session URL in a new tab | Role lost; new anonymous `sub`; `GET /sessions/{id}` -> 403 "Not a member of this session" | Role lost; new anonymous `sub`; 403 "Not a member of this session" |
| Close and reopen the browser | Role lost; new anonymous `sub`; 403 "Not a member of this session" | Role lost; new anonymous `sub`; 403 "Not a member of this session" |
| Mobile return from another app | Retained after tab backgrounding and after a reload on return (emulated) | Retained after tab backgrounding and after a reload on return (emulated) |
| Original invite after claim | n/a | Public preview still returns 200; clicking Join with the same or a fresh identity returns 400 "Invite already claimed" |

Notes:

- A fresh tab or browser restart causes `AuthManager` to authenticate a new
  anonymous user. The new tab/reopened page then has its own new
  `sessionStorage` token; the old identity is not reused.
- The emulated app switch only backgrounds the tab. On physical mobile
  browsers, OS memory pressure can discard the tab and reload it on return
  (sessionStorage normally survives same-tab reload), or discard/recreate the
  browsing context (identity lost). Physical iOS/Android devices were not
  tested, so no persistence is guaranteed there.
- A browser's "duplicate tab" action may copy `sessionStorage` in some
  browsers; the tested case was opening the same URL in a new tab, which
  starts with empty storage.
- The guest is locked out once their identity is lost: the invite is already
  claimed, and the public preview does not reveal claimed status. The host
  also has no recovery path for the anonymous identity.

#### Real security difference under same-origin XSS

Both `sessionStorage` and `localStorage` are readable and writable by any
JavaScript running on the same origin. Under a same-origin XSS vulnerability
neither is a security boundary: the script can read the bearer token from
either storage and exfiltrate it. The backend cannot distinguish the stolen
token from the legitimate client and will accept it until its `exp` (30
minutes by default); an attacker can refresh it through the grace window,
subject to the `auth_time` absolute cap (24 hours by default).

The differences are lifetime and blast radius, not XSS resistance:

- `sessionStorage` is scoped to one tab, survives reloads and same-tab
  navigations, and is cleared when the tab closes. It is not shared with new
  tabs.
- `localStorage` is shared by every tab on the origin and persists across
  browser restarts until explicitly cleared. That gives any later XSS on the
  origin a longer window to harvest the token, exposes the same identity to
  every tab (and can collide if one browser tab is host and another is guest),
  and keeps the credential available even after the original tab closes.
- A 24-hour cap on persisted storage bounds the client-side lifetime to the
  same scale as the API's absolute authentication cap, but does not reduce
  in-tab XSS exposure while the token is valid. Clearing on `auth_time` cap
  and token expiry is required; server-side access tokens remain valid until
  their own `exp`.

#### Options considered

1. **`localStorage` with a 24-hour cap (recommended for the next phase):**
   keep memory as the primary copy and store the token plus a validated
   `auth_time`/stored timestamp in `localStorage`; reject and clear entries
   with invalid claims, expired tokens, or `auth_time` older than 24 hours;
   handle unavailable storage by falling back to memory. This fixes reload,
   new tab, browser close/reopen, and mobile return without backend changes.
   Tradeoffs: persistent XSS-readable credential up to 24 hours, shared
   identity across tabs of the same browser profile, and new-tab host/guest
   collision if both roles are opened in one browser.
2. **Resume code (server-issued recovery):** on session create/join, the API
   issues a high-entropy recovery code stored hashed server-side with an
   expiry, and a rate-limited endpoint exchanges it for a new token for the
   same user id. The user saves the code outside the browser; it works across
   devices, tabs, and browser restarts, and avoids keeping a persistent token
   in browser storage. Tradeoffs: new schema/API/UI work, another bearer
   secret that can be shared or phished, rate limiting needed, and the host
   must remember to save the code before losing the tab.
3. **Keep `sessionStorage` only (status quo):** lowest persistence and
   smallest exposure window, but identity is lost on new tabs and browser
   restarts, and the guest cannot rejoin a claimed invite. Would need explicit
   UX warnings and still leaves broken recovery.

#### Recommendation

Option 1 (`localStorage` fallback capped at 24 hours from `auth_time`) was
accepted and implemented on 2026-12-21, paired with the existing
CSP/no-third-party-scripts posture and tests for malformed, expired, and
over-cap entries, refresh-failure cleanup, and leave. Option 2 (resume code)
remains the stronger long-term answer for cross-device recovery and can be
added later, but it is a larger backend/UI change and still relies on a bearer
credential.
