import type {
  ClosureCreatedMessage,
  ClosureRemovedMessage,
  ClosureResponse,
  Coordinate,
  ProposalCreatedMessage,
  ProposalResponse,
  ProposalUpdatedMessage,
  SessionSettingsResponse,
  SettingsUpdatedMessage,
  SnapshotMessage,
} from "@contracts/realtime";

export type RealtimeStateEvent =
  | ClosureCreatedMessage
  | ClosureRemovedMessage
  | ProposalCreatedMessage
  | ProposalUpdatedMessage
  | SettingsUpdatedMessage;

export type ParsedRealtimeMessage =
  | { type: "snapshot"; snapshot: SnapshotMessage }
  | { type: "event"; event: RealtimeStateEvent }
  | { type: "ping" }
  | { type: "pong" }
  | { type: "error"; code: string; message: string }
  | { type: "other" };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isString(value: unknown): value is string {
  return typeof value === "string";
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isCoordinate(value: unknown): value is Coordinate {
  return isRecord(value) && isFiniteNumber(value.lat) && isFiniteNumber(value.lon);
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(isString);
}

function isClosureResponse(value: unknown): value is ClosureResponse {
  return (
    isRecord(value) &&
    isString(value.id) &&
    isString(value.session_id) &&
    isStringArray(value.edge_ids) &&
    isStringArray(value.edge_polylines) &&
    isString(value.label) &&
    isString(value.created_by) &&
    isString(value.created_at) &&
    isNullableString(value.expires_at) &&
    isNullableString(value.removed_at) &&
    isString(value.graph_sha)
  );
}

function isProposalResult(value: unknown): boolean {
  if (!isRecord(value)) return false;
  if (!isString(value.polyline6) || !isStringArray(value.edge_ids)) return false;
  if (!isFiniteNumber(value.distance_m) || !isFiniteNumber(value.duration_s)) {
    return false;
  }
  if (!Array.isArray(value.snapped_via)) return false;
  return value.snapped_via.every(
    (item) =>
      isRecord(item) &&
      (item.kind === "origin" || item.kind === "via" || item.kind === "destination") &&
      (item.via_index === null || isFiniteNumber(item.via_index)) &&
      isString(item.edge_id) &&
      isFiniteNumber(item.node_id) &&
      isFiniteNumber(item.edge_distance_m) &&
      isFiniteNumber(item.node_distance_m),
  );
}

function isProposalResponse(value: unknown): value is ProposalResponse {
  return (
    isRecord(value) &&
    isString(value.id) &&
    isString(value.session_id) &&
    isFiniteNumber(value.seq) &&
    isString(value.created_by) &&
    isCoordinate(value.origin) &&
    isCoordinate(value.destination) &&
    Array.isArray(value.via_points) &&
    value.via_points.every(isCoordinate) &&
    isStringArray(value.blocked_edge_ids) &&
    isProposalResult(value.result) &&
    isString(value.note) &&
    isString(value.status) &&
    typeof value.auto_accepted === "boolean" &&
    isString(value.created_at) &&
    isString(value.expires_at) &&
    isNullableString(value.decided_at) &&
    isNullableString(value.decided_by) &&
    isString(value.graph_sha)
  );
}

function isSettings(value: unknown): value is SessionSettingsResponse {
  return (
    isRecord(value) && typeof value.auto_accept_host_proposals === "boolean"
  );
}

function isSnapshotMessage(value: unknown): value is SnapshotMessage {
  if (!isRecord(value) || value.type !== "snapshot") return false;
  if (!isString(value.session_id) || !isString(value.status)) return false;
  if (!isFiniteNumber(value.version) || !isString(value.host_id)) return false;
  if (!(value.guest_id === undefined || isNullableString(value.guest_id))) {
    return false;
  }
  if (!Array.isArray(value.closures) || !value.closures.every(isClosureResponse)) {
    return false;
  }
  if (!(value.pending_proposal === undefined || value.pending_proposal === null || isProposalResponse(value.pending_proposal))) {
    return false;
  }
  if (!(value.accepted_proposal === undefined || value.accepted_proposal === null || isProposalResponse(value.accepted_proposal))) {
    return false;
  }
  return isSettings(value.settings);
}

function isSessionEventEnvelope(
  value: Record<string, unknown>,
  type: string,
): boolean {
  return (
    value.type === type &&
    isString(value.session_id) &&
    isFiniteNumber(value.version)
  );
}

function parseStateEvent(value: unknown): RealtimeStateEvent | null {
  if (!isRecord(value) || !isString(value.type)) return null;

  if (
    isSessionEventEnvelope(value, "closure.created") ||
    isSessionEventEnvelope(value, "closure.removed")
  ) {
    if (!isClosureResponse(value.closure)) return null;
    return value as unknown as RealtimeStateEvent;
  }

  if (
    isSessionEventEnvelope(value, "proposal.created") ||
    isSessionEventEnvelope(value, "proposal.updated")
  ) {
    if (!isProposalResponse(value.proposal)) return null;
    return value as unknown as RealtimeStateEvent;
  }

  if (isSessionEventEnvelope(value, "settings.updated")) {
    if (!isSettings(value.settings)) return null;
    return value as unknown as RealtimeStateEvent;
  }

  return null;
}

/**
 * Parse untrusted WebSocket payloads. Returns null for unknown/malformed
 * frames; callers ignore them without touching session state.
 */
export function parseRealtimeMessage(raw: unknown): ParsedRealtimeMessage | null {
  let value: unknown = raw;
  if (typeof raw === "string") {
    try {
      value = JSON.parse(raw) as unknown;
    } catch {
      return null;
    }
  }
  if (!isRecord(value) || !isString(value.type)) return null;

  switch (value.type) {
    case "snapshot":
      return isSnapshotMessage(value)
        ? { type: "snapshot", snapshot: value }
        : null;
    case "ping":
      return { type: "ping" };
    case "pong":
      return { type: "pong" };
    case "error":
      return {
        type: "error",
        code: isString(value.code) && value.code ? value.code : "unknown_error",
        message:
          isString(value.message) && value.message
            ? value.message
            : "The server reported an error.",
      };
    case "closure.created":
    case "closure.removed":
    case "proposal.created":
    case "proposal.updated":
    case "settings.updated": {
      const event = parseStateEvent(value);
      return event ? { type: "event", event } : null;
    }
    case "guest_position":
      return { type: "other" };
    default:
      return { type: "other" };
  }
}
