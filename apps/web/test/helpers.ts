import type {
  ClosureResponse,
  ProposalResponse,
  SnapshotMessage,
} from "@contracts/realtime";

import { initialRealtimeState, reduceRealtime, type RealtimeState } from "@/lib/realtime/reducer";

export function makeToken(claims: {
  sub?: string;
  exp?: number;
  iat?: number;
  auth_time?: number;
}): string {
  const encode = (value: unknown): string =>
    btoa(JSON.stringify(value))
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
  return `${encode({ alg: "HS256", typ: "JWT" })}.${encode(claims)}.signature`;
}

export function makeClosure(
  overrides: Partial<ClosureResponse> = {},
): ClosureResponse {
  return {
    id: "closure-1",
    session_id: "session-1",
    edge_ids: ["e1"],
    edge_polylines: [],
    label: "Bridge out",
    created_by: "host-1",
    created_at: "2026-12-21T10:00:00Z",
    expires_at: "2026-12-21T11:00:00Z",
    removed_at: null,
    graph_sha: "graph-sha",
    ...overrides,
  };
}

export function makeProposal(
  overrides: Partial<ProposalResponse> = {},
): ProposalResponse {
  return {
    id: "proposal-1",
    session_id: "session-1",
    seq: 1,
    created_by: "host-1",
    origin: { lat: 12.9, lon: 77.59 },
    destination: { lat: 12.902, lon: 77.592 },
    via_points: [],
    blocked_edge_ids: [],
    result: {
      polyline6: "polyline",
      edge_ids: ["e1"],
      distance_m: 432,
      duration_s: 52.1,
      snapped_via: [],
    },
    note: "Take the ring road",
    status: "pending",
    auto_accepted: false,
    created_at: "2026-12-21T10:00:00Z",
    expires_at: "2026-12-21T10:05:00Z",
    decided_at: null,
    decided_by: null,
    graph_sha: "graph-sha",
    ...overrides,
  };
}

export function makeSnapshot(
  overrides: Partial<SnapshotMessage> = {},
): SnapshotMessage {
  return {
    type: "snapshot",
    session_id: "session-1",
    status: "active",
    version: 1,
    host_id: "host-1",
    guest_id: "guest-1",
    closures: [],
    pending_proposal: null,
    accepted_proposal: null,
    settings: { auto_accept_host_proposals: false },
    ...overrides,
  };
}

export function stateFromSnapshot(snapshot: SnapshotMessage): RealtimeState {
  return reduceRealtime(initialRealtimeState, { type: "snapshot", message: snapshot });
}
