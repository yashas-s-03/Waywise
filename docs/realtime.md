# Realtime route-control protocol

The FastAPI WebSocket endpoint is `/ws/sessions/{session_id}`. It carries
server-to-client realtime state for one session; every state-changing REST
command is still made over HTTP. The message schemas are defined as Pydantic
models in `apps/api/app/route_control/schemas.py` (state events and snapshot)
and `apps/api/app/api/websocket.py` (auth/control messages).

## Connection lifecycle

1. Open `ws://<api-host>/ws/sessions/{session_id}` (or `wss://`).
2. Send `{"type":"auth","token":"<jwt>"}` as the first text message.
3. On success the server immediately sends one `snapshot` message. The
   snapshot contains the active closures, the current pending proposal, the
   last accepted proposal, and the guest's session settings.
4. The server fans out state events to members of that session only. Every
   state message has `session_id` and the session's monotonic `version`.
   Versions increase whenever a REST command or an observed expiry changes
   session state.
5. Reconnect and repeat authentication to get a fresh snapshot; clients may
   compare `version` with their last seen version to discard stale state.

An outsider or non-member is rejected with `{"type":"error","code":"forbidden",
...}` and the socket is closed. A missing, expired, ended, or revoked session
is rejected with `session_not_found`. Server errors use
`{"type":"error","code":"...","message":"..."}`.

## Versioning, snapshots, and resync

- `sessions.version` starts at `1` and is incremented inside the same SQL
  transaction as each state change (closure create/remove, proposal create or
  transition, settings update, observed expiry). Every message carries the
  resulting session version; several messages produced by one transaction
  (for example a superseded proposal update followed by the new
  `proposal.created`) share that version and are delivered in order.
- A `snapshot` is the authoritative full state for a session at its current
  version. Reconnecting always produces a fresh snapshot, and the server sends
  no event history replay.
- Clients must treat versions per session as monotonic: ignore duplicate or
  stale events and snapshots older than the state they already have, and apply
  at most one version ahead. On a version gap, a missing snapshot, or a
  connection loss the client marks state non-live and resyncs through REST
  (`GET /sessions/{id}`, `GET /sessions/{id}/closures`, and
  `GET /sessions/{id}/proposals/current`), then reconnects for a fresh
  snapshot. A REST resync with a stale version is ignored. State is shown as
  live again only after a fresh snapshot arrives.
- Observed expiry can bump the version when a client connects or reads state;
  those clients receive the resulting `proposal.updated` (`status:
  "expired"`) after the snapshot or triggering response, never before the
  transaction commits.

The existing control messages remain available: client `ping` receives
`pong`, and the guest may send `guest_position` (`lat`, `lng`, `version`),
which is fanned out to members as a `guest_position` message. Commands that
mutate closures, proposals, or settings are HTTP-only.

## Delivery guarantees

- An event is published only after the SQL transaction that produced it has
  committed. A failed or rolled-back transaction emits nothing.
- Events are scoped to one session and are delivered only to connected
  members of that session (host or guest).
- Expiry is evaluated lazily on reads and transitions (there is no background
  job). When an expired pending proposal is observed, a `proposal.updated`
  message with `status: "expired"` is emitted even if the triggering HTTP read
  returns the already-expired list/current state or the triggering transition
  returns HTTP 409.
- Creating a new proposal supersedes any previous pending proposal in the
  same transaction; the superseded proposal is announced with
  `proposal.updated` (`status: "superseded"`) before the new
  `proposal.created`.

## Message schemas and examples

All timestamps are ISO-8601 UTC strings. IDs are UUID strings. Coordinates are
`{"lat": <float>, "lon": <float>}`. The examples below use illustrative IDs,
coordinates, and geometry.

Every `ClosureResponse` — REST create/list/delete, `closure.created` and
`closure.removed` events, and the `snapshot` `closures` array — includes
`edge_polylines`: precision-6 encoded polylines aligned one-to-one with
`edge_ids`, computed from the loaded routing graph when the response is built
and never stored in the database. Closures are resolved with one batched
geometry lookup per response (not per closure), capped at 400 unique edge IDs
(200 active closures × at most 2 directed edges). If any edge ID of a closure
is absent from the loaded graph (for example after the graph SHA changed) or
falls beyond the cap, that closure's `edge_polylines` is `[]` while the rest
of the response still succeeds.

### `snapshot`

Sent once after successful authentication. `closures` lists only active
(unremoved and unexpired) closures. `pending_proposal` is at most one pending
proposal; `accepted_proposal` is the last accepted proposal (the guest's
current route), or `null`.

```json
{
  "type": "snapshot",
  "session_id": "11111111-1111-4111-8111-111111111111",
  "status": "active",
  "version": 7,
  "host_id": "22222222-2222-4222-8222-222222222222",
  "guest_id": "33333333-3333-4333-8333-333333333333",
  "closures": [
    {
      "id": "44444444-4444-4444-8444-444444444444",
      "session_id": "11111111-1111-4111-8111-111111111111",
      "edge_ids": ["10001:1001:1002:0", "10001:1002:1001:0"],
      "edge_polylines": ["_ijrW_~u~rC?o}@", "_ijrWo|w~rC?n}@"],
      "label": "Bridge out",
      "created_by": "22222222-2222-4222-8222-222222222222",
      "created_at": "2026-12-21T10:00:00Z",
      "expires_at": "2026-12-21T11:00:00Z",
      "removed_at": null,
      "graph_sha": "b948b464de7cf6cc0112d9deec220d179ca7c4d72c6831f0cbed9cf03df516a0"
    }
  ],
  "pending_proposal": {
    "id": "66666666-6666-4666-8666-666666666666",
    "session_id": "11111111-1111-4111-8111-111111111111",
    "seq": 2,
    "created_by": "22222222-2222-4222-8222-222222222222",
    "origin": {"lat": 12.9, "lon": 77.59},
    "destination": {"lat": 12.902, "lon": 77.592},
    "via_points": [],
    "blocked_edge_ids": ["10001:1001:1002:0", "10001:1002:1001:0"],
    "result": {
      "polyline6": "_p~iF~ps|U_ulLnnqC_mqNvxq`@",
      "edge_ids": ["10000:1000:1001:0", "10002:1002:1003:0"],
      "distance_m": 432.5,
      "duration_s": 52.1,
      "snapped_via": [
        {
          "kind": "origin",
          "via_index": null,
          "edge_id": "10000:1000:1001:0",
          "node_id": 1000,
          "edge_distance_m": 3.2,
          "node_distance_m": 0.0
        },
        {
          "kind": "destination",
          "via_index": null,
          "edge_id": "10002:1002:1003:0",
          "node_id": 1003,
          "edge_distance_m": 1.5,
          "node_distance_m": 2.1
        }
      ]
    },
    "note": "Take the ring road",
    "status": "pending",
    "auto_accepted": false,
    "created_at": "2026-12-21T10:02:00Z",
    "expires_at": "2026-12-21T10:07:00Z",
    "decided_at": null,
    "decided_by": null,
    "graph_sha": "b948b464de7cf6cc0112d9deec220d179ca7c4d72c6831f0cbed9cf03df516a0"
  },
  "accepted_proposal": {
    "id": "55555555-5555-4555-8555-555555555555",
    "session_id": "11111111-1111-4111-8111-111111111111",
    "seq": 1,
    "created_by": "22222222-2222-4222-8222-222222222222",
    "origin": {"lat": 12.9, "lon": 77.59},
    "destination": {"lat": 12.902, "lon": 77.592},
    "via_points": [],
    "blocked_edge_ids": [],
    "result": {
      "polyline6": "_p~iF~ps|U_ulLnnqC_mqNvxq`@",
      "edge_ids": ["10000:1000:1001:0", "10001:1001:1002:0"],
      "distance_m": 216.8,
      "duration_s": 26.0,
      "snapped_via": [
        {
          "kind": "origin",
          "via_index": null,
          "edge_id": "10000:1000:1001:0",
          "node_id": 1000,
          "edge_distance_m": 3.2,
          "node_distance_m": 0.0
        },
        {
          "kind": "destination",
          "via_index": null,
          "edge_id": "10001:1001:1002:0",
          "node_id": 1002,
          "edge_distance_m": 1.5,
          "node_distance_m": 2.1
        }
      ]
    },
    "note": "Original route",
    "status": "accepted",
    "auto_accepted": false,
    "created_at": "2026-12-21T10:00:00Z",
    "expires_at": "2026-12-21T10:05:00Z",
    "decided_at": "2026-12-21T10:00:20Z",
    "decided_by": "33333333-3333-4333-8333-333333333333",
    "graph_sha": "b948b464de7cf6cc0112d9deec220d179ca7c4d72c6831f0cbed9cf03df516a0"
  },
  "settings": {"auto_accept_host_proposals": false}
}
```

### `closure.created`

Published after the host creates a closure. `edge_ids` contains the snapped
directed edge and its reverse edges, expanded server-side; `edge_polylines`
contains the aligned precision-6 geometry from the loaded graph; `expires_at`
may be `null` for a closure without a time limit.

```json
{
  "type": "closure.created",
  "session_id": "11111111-1111-4111-8111-111111111111",
  "version": 2,
  "closure": {
    "id": "44444444-4444-4444-8444-444444444444",
    "session_id": "11111111-1111-4111-8111-111111111111",
    "edge_ids": ["10001:1001:1002:0", "10001:1002:1001:0"],
    "edge_polylines": ["_ijrW_~u~rC?o}@", "_ijrWo|w~rC?n}@"],
    "label": "Bridge out",
    "created_by": "22222222-2222-4222-8222-222222222222",
    "created_at": "2026-12-21T10:00:00Z",
    "expires_at": "2026-12-21T11:00:00Z",
    "removed_at": null,
    "graph_sha": "b948b464de7cf6cc0112d9deec220d179ca7c4d72c6831f0cbed9cf03df516a0"
  }
}
```

### `closure.removed`

Published after the host removes an active closure. The full closure is
included with `removed_at` set and read-time `edge_polylines`; removed closures
are never active again.

```json
{
  "type": "closure.removed",
  "session_id": "11111111-1111-4111-8111-111111111111",
  "version": 3,
  "closure": {
    "id": "44444444-4444-4444-8444-444444444444",
    "session_id": "11111111-1111-4111-8111-111111111111",
    "edge_ids": ["10001:1001:1002:0", "10001:1002:1001:0"],
    "edge_polylines": ["_ijrW_~u~rC?o}@", "_ijrWo|w~rC?n}@"],
    "label": "Bridge out",
    "created_by": "22222222-2222-4222-8222-222222222222",
    "created_at": "2026-12-21T10:00:00Z",
    "expires_at": "2026-12-21T11:00:00Z",
    "removed_at": "2026-12-21T10:05:00Z",
    "graph_sha": "b948b464de7cf6cc0112d9deec220d179ca7c4d72c6831f0cbed9cf03df516a0"
  }
}
```

### `proposal.created`

Published after the host creates a proposal. The server recomputes the route
from the submitted origin/destination/via points, blocked edge IDs, active
closures, and graph; `result` is the authoritative server snapshot. The
`blocked_edge_ids` field is the effective set (explicit IDs plus active closure
edges when `use_closures` is true, capped by configuration).

When the guest has enabled `auto_accept_host_proposals`, the proposal is
stored already accepted: this message carries `status: "accepted"`,
`auto_accepted: true`, and `decided_by` equal to the guest's user ID.

```json
{
  "type": "proposal.created",
  "session_id": "11111111-1111-4111-8111-111111111111",
  "version": 4,
  "proposal": {
    "id": "55555555-5555-4555-8555-555555555555",
    "session_id": "11111111-1111-4111-8111-111111111111",
    "seq": 1,
    "created_by": "22222222-2222-4222-8222-222222222222",
    "origin": {"lat": 12.9, "lon": 77.59},
    "destination": {"lat": 12.902, "lon": 77.592},
    "via_points": [],
    "blocked_edge_ids": ["10001:1001:1002:0", "10001:1002:1001:0"],
    "result": {
      "polyline6": "_p~iF~ps|U_ulLnnqC_mqNvxq`@",
      "edge_ids": ["10000:1000:1001:0", "10002:1002:1003:0"],
      "distance_m": 432.5,
      "duration_s": 52.1,
      "snapped_via": [
        {
          "kind": "origin",
          "via_index": null,
          "edge_id": "10000:1000:1001:0",
          "node_id": 1000,
          "edge_distance_m": 3.2,
          "node_distance_m": 0.0
        },
        {
          "kind": "destination",
          "via_index": null,
          "edge_id": "10002:1002:1003:0",
          "node_id": 1003,
          "edge_distance_m": 1.5,
          "node_distance_m": 2.1
        }
      ]
    },
    "note": "Take the ring road",
    "status": "pending",
    "auto_accepted": false,
    "created_at": "2026-12-21T10:00:00Z",
    "expires_at": "2026-12-21T10:05:00Z",
    "decided_at": null,
    "decided_by": null,
    "graph_sha": "b948b464de7cf6cc0112d9deec220d179ca7c4d72c6831f0cbed9cf03df516a0"
  }
}
```

### `proposal.updated`

Published whenever a proposal's status changes after creation: guest
`accepted` or `declined`, host `withdrawn`, host replacement `superseded`, or
observed `expired`. The message contains the complete proposal after the
change. `decided_at` and `decided_by` are set for accepted, declined, and
withdrawn; expired and superseded record `decided_at` with `decided_by` `null`.

```json
{
  "type": "proposal.updated",
  "session_id": "11111111-1111-4111-8111-111111111111",
  "version": 5,
  "proposal": {
    "id": "55555555-5555-4555-8555-555555555555",
    "session_id": "11111111-1111-4111-8111-111111111111",
    "seq": 1,
    "created_by": "22222222-2222-4222-8222-222222222222",
    "origin": {"lat": 12.9, "lon": 77.59},
    "destination": {"lat": 12.902, "lon": 77.592},
    "via_points": [],
    "blocked_edge_ids": ["10001:1001:1002:0", "10001:1002:1001:0"],
    "result": {
      "polyline6": "_p~iF~ps|U_ulLnnqC_mqNvxq`@",
      "edge_ids": ["10000:1000:1001:0", "10002:1002:1003:0"],
      "distance_m": 432.5,
      "duration_s": 52.1,
      "snapped_via": [
        {
          "kind": "origin",
          "via_index": null,
          "edge_id": "10000:1000:1001:0",
          "node_id": 1000,
          "edge_distance_m": 3.2,
          "node_distance_m": 0.0
        },
        {
          "kind": "destination",
          "via_index": null,
          "edge_id": "10002:1002:1003:0",
          "node_id": 1003,
          "edge_distance_m": 1.5,
          "node_distance_m": 2.1
        }
      ]
    },
    "note": "Take the ring road",
    "status": "accepted",
    "auto_accepted": false,
    "created_at": "2026-12-21T10:00:00Z",
    "expires_at": "2026-12-21T10:05:00Z",
    "decided_at": "2026-12-21T10:00:20Z",
    "decided_by": "33333333-3333-4333-8333-333333333333",
    "graph_sha": "b948b464de7cf6cc0112d9deec220d179ca7c4d72c6831f0cbed9cf03df516a0"
  }
}
```

### `settings.updated`

Published when the guest changes `auto_accept_host_proposals`.

```json
{
  "type": "settings.updated",
  "session_id": "11111111-1111-4111-8111-111111111111",
  "version": 6,
  "settings": {"auto_accept_host_proposals": true}
}
```
