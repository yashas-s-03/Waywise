# ADR 0003: Authentication via anonymous accounts and short-lived JWT

- Status: Accepted
- Date: 2026-12-18

## Context

Firebase Auth is removed. The product needs anonymous accounts (host and guest sign up without a provider). Access must be enforced server-side; client-sent roles are never trusted.

## Decision

- `POST /auth/anonymous` creates a user and returns a signed JWT (HS256 via PyJWT).
- JWT contains `sub` (user id), `iat`, `exp`, and `auth_time` (original anonymous
  authentication time); short-lived and configurable via `JWT_SECRET`,
  `JWT_EXPIRE_MINUTES`, `JWT_REFRESH_GRACE_MINUTES`, and `JWT_AUTH_MAX_MINUTES`.
- `POST /auth/refresh` accepts a correctly signed token (including one expired
  within the grace window) and returns a new token for the same `sub`,
  preserving the original `auth_time`; tokens older than the absolute cap or
  missing `auth_time` must re-authenticate. Response codes are typed 401s:
  `missing_token`, `invalid_signature`, `invalid_token`, `missing_auth_time`,
  `token_expired`, `auth_max_exceeded`, `unknown_user`.
- A reusable `get_current_user` dependency verifies the token.
- A reusable `require_role(session_id, host|guest)` dependency is used by every session endpoint; the user's identity is derived from the verified token, never from request bodies.
- Invitation tokens are >=128 bits of entropy; only the SHA-256 hash is stored; they expire and can be revoked; a guest may claim an invitation only once.

## Alternatives considered

- Firebase anonymous auth: rejected (Firebase removed).
- No auth: rejected (sessions and roles must be enforced).

## Consequences

- All authorization tests are pytest (authorization matrix) instead of Firestore rules tests.
