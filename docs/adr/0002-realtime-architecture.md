# ADR 0002: Realtime via FastAPI WebSocket

- Status: Accepted
- Date: 2026-12-18

## Context

The legacy app used Firestore `onSnapshot`. The stack override replaces Firebase with PostgreSQL and requires realtime updates without a Firebase dependency. Realtime must survive reconnects and deliver versioned state.

## Decision

- Realtime is a FastAPI WebSocket endpoint: `/ws/sessions/{session_id}`.
- Messages are a versioned, discriminated union (Pydantic model), with every state message carrying the session's monotonic `version`.
- On connect the server sends a full `snapshot`; clients reconnect with exponential backoff plus jitter and send `last_version`; the server replies with a fresh snapshot.
- Heartbeats detect dead connections.
- A `ConnectionHub` abstraction (`publish(session_id, message)`, `subscribe`) with an in-memory default and an optional Redis pub/sub implementation behind the same interface.
- Commands (create proposal, respond, closures) go through REST; the WebSocket is for server-to-client fan-out plus guest position.

## Alternatives considered

- Firestore `onSnapshot`: rejected (Firebase removed by the stack override).
- Polling: rejected (inefficient and no push).

## Consequences

- Reconnection is our responsibility; a single-process hub does not scale horizontally without Redis pub/sub.
