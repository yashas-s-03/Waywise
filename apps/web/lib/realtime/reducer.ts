import type {
  ClosureResponse,
  ProposalResponse,
  SessionSettingsResponse,
  SnapshotMessage,
} from "@contracts/realtime";

import type { RealtimeStateEvent } from "./messages";

export interface RealtimeSnapshot {
  sessionId: string;
  status: string;
  version: number;
  hostId: string;
  guestId: string | null;
  closures: ClosureResponse[];
  pendingProposal: ProposalResponse | null;
  acceptedProposal: ProposalResponse | null;
  declinedProposal: ProposalResponse | null;
  /** Latest proposal that left pending as expired, withdrawn, or superseded. */
  endedProposal: ProposalResponse | null;
  settings: SessionSettingsResponse;
}

export interface RealtimeState {
  snapshot: RealtimeSnapshot | null;
  version: number;
  resyncRequired: boolean;
}

export const initialRealtimeState: RealtimeState = {
  snapshot: null,
  version: 0,
  resyncRequired: false,
};

export type RealtimeAction =
  | { type: "snapshot"; message: SnapshotMessage }
  | { type: "event"; message: RealtimeStateEvent }
  | {
      type: "resync";
      version: number;
      status: string;
      hostId: string;
      guestId: string | null;
      closures: ClosureResponse[];
      pendingProposal: ProposalResponse | null;
      acceptedProposal: ProposalResponse | null;
      declinedProposal?: ProposalResponse | null;
      settings?: SessionSettingsResponse;
    };

function snapshotFromMessage(message: SnapshotMessage): RealtimeSnapshot {
  return {
    sessionId: message.session_id,
    status: message.status,
    version: message.version,
    hostId: message.host_id,
    guestId: message.guest_id ?? null,
    closures: message.closures ?? [],
    pendingProposal: message.pending_proposal ?? null,
    acceptedProposal: message.accepted_proposal ?? null,
    declinedProposal: null,
    endedProposal: null,
    settings: message.settings,
  };
}

function applyEvent(
  snapshot: RealtimeSnapshot,
  event: RealtimeStateEvent,
): RealtimeSnapshot {
  switch (event.type) {
    case "closure.created": {
      const existingIndex = snapshot.closures.findIndex(
        (closure) => closure.id === event.closure.id,
      );
      const closures =
        existingIndex === -1
          ? [...snapshot.closures, event.closure]
          : snapshot.closures.map((closure, index) =>
              index === existingIndex ? event.closure : closure,
            );
      return { ...snapshot, version: event.version, closures };
    }
    case "closure.removed": {
      const closures = snapshot.closures.filter(
        (closure) => closure.id !== event.closure.id,
      );
      return { ...snapshot, version: event.version, closures };
    }
    case "proposal.created": {
      const proposal = event.proposal;
      if (proposal.status === "accepted") {
        return {
          ...snapshot,
          version: event.version,
          pendingProposal:
            snapshot.pendingProposal?.id === proposal.id
              ? null
              : snapshot.pendingProposal,
          acceptedProposal: proposal,
          endedProposal: null,
        };
      }
      if (proposal.status !== "pending") {
        return { ...snapshot, version: event.version };
      }
      const current = snapshot.pendingProposal;
      if (current && current.id !== proposal.id && current.seq > proposal.seq) {
        // Stale replay of an older created event.
        return { ...snapshot, version: event.version };
      }
      return { ...snapshot, version: event.version, pendingProposal: proposal };
    }
    case "proposal.updated": {
      const proposal = event.proposal;
      let pendingProposal = snapshot.pendingProposal;
      let acceptedProposal = snapshot.acceptedProposal;
      let declinedProposal = snapshot.declinedProposal;
      let endedProposal = snapshot.endedProposal;
      if (proposal.status === "accepted") {
        acceptedProposal = proposal;
        if (pendingProposal?.id === proposal.id) pendingProposal = null;
        endedProposal = null;
      } else if (proposal.status === "pending") {
        pendingProposal = proposal;
      } else {
        if (pendingProposal?.id === proposal.id) pendingProposal = null;
        if (proposal.status === "declined") {
          declinedProposal = proposal;
          endedProposal = null;
        } else if (
          proposal.status === "expired" ||
          proposal.status === "withdrawn" ||
          proposal.status === "superseded"
        ) {
          endedProposal = proposal;
        }
      }
      return {
        ...snapshot,
        version: event.version,
        pendingProposal,
        acceptedProposal,
        declinedProposal,
        endedProposal,
      };
    }
    case "settings.updated":
      return {
        ...snapshot,
        version: event.version,
        settings: event.settings,
      };
    default:
      return snapshot;
  }
}

/**
 * Pure realtime state reducer.
 *
 * - snapshots replace state and clear resync flags
 * - events must be for the current session and at most one version ahead
 * - stale/duplicate events are ignored; multiple events may share a version
 * - version gaps and pre-snapshot events mark `resyncRequired` without
 *   applying the event
 */
export function reduceRealtime(
  state: RealtimeState,
  action: RealtimeAction,
): RealtimeState {
  switch (action.type) {
    case "snapshot": {
      const { message } = action;
      if (message.type !== "snapshot") return state;
      if (
        state.snapshot &&
        state.snapshot.sessionId === message.session_id &&
        message.version < state.version
      ) {
        // Never regress to an older snapshot.
        return state;
      }
      return {
        snapshot: snapshotFromMessage(message),
        version: message.version,
        resyncRequired: false,
      };
    }
    case "event": {
      const snapshot = state.snapshot;
      if (!snapshot) {
        return { ...state, resyncRequired: true };
      }
      const { message } = action;
      if (message.session_id !== snapshot.sessionId) {
        return state;
      }
      if (state.resyncRequired) {
        return state;
      }
      if (message.version < state.version) {
        // Duplicate or out-of-order stale event.
        return state;
      }
      if (message.version > state.version + 1) {
        // Version gap: do not apply partial or out-of-order state.
        return { ...state, resyncRequired: true };
      }
      const nextSnapshot = applyEvent(snapshot, message);
      return {
        snapshot: nextSnapshot,
        version: Math.max(state.version, message.version),
        resyncRequired: false,
      };
    }
    case "resync": {
      const snapshot = state.snapshot;
      if (!snapshot) return state;
      if (action.version < state.version) return state;
      return {
        snapshot: {
          ...snapshot,
          status: action.status,
          version: action.version,
          hostId: action.hostId,
          guestId: action.guestId,
          closures: action.closures,
          pendingProposal: action.pendingProposal,
          acceptedProposal: action.acceptedProposal,
          declinedProposal:
            action.declinedProposal === undefined
              ? snapshot.declinedProposal
              : action.declinedProposal,
          endedProposal:
            action.pendingProposal ||
            (action.acceptedProposal !== null &&
              action.acceptedProposal.id !== snapshot.acceptedProposal?.id)
              ? null
              : snapshot.endedProposal,
          settings: action.settings ?? snapshot.settings,
        },
        version: action.version,
        resyncRequired: false,
      };
    }
  }
}
