import { describe, expect, it } from "vitest";

import {
  makeClosure,
  makeProposal,
  makeSnapshot,
  stateFromSnapshot,
} from "@/test/helpers";

import {
  initialRealtimeState,
  reduceRealtime,
  type RealtimeState,
} from "./reducer";

const SESSION = "session-1";

describe("reduceRealtime", () => {
  it("applies in-order closure, proposal and settings events", () => {
    let state = stateFromSnapshot(makeSnapshot({ version: 1 }));
    expect(state.snapshot?.version).toBe(1);
    expect(state.resyncRequired).toBe(false);

    const closure = makeClosure({ id: "closure-1" });
    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "closure.created",
        session_id: SESSION,
        version: 2,
        closure,
      },
    });
    expect(state.version).toBe(2);
    expect(state.snapshot?.closures).toEqual([closure]);

    const pending = makeProposal({ id: "proposal-1", status: "pending" });
    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "proposal.created",
        session_id: SESSION,
        version: 3,
        proposal: pending,
      },
    });
    expect(state.version).toBe(3);
    expect(state.snapshot?.pendingProposal?.id).toBe("proposal-1");

    const accepted = makeProposal({
      id: "proposal-1",
      status: "accepted",
      decided_at: "2026-12-21T10:00:20Z",
      decided_by: "guest-1",
    });
    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "proposal.updated",
        session_id: SESSION,
        version: 4,
        proposal: accepted,
      },
    });
    expect(state.version).toBe(4);
    expect(state.snapshot?.pendingProposal).toBeNull();
    expect(state.snapshot?.acceptedProposal?.id).toBe("proposal-1");

    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "settings.updated",
        session_id: SESSION,
        version: 5,
        settings: { auto_accept_host_proposals: true },
      },
    });
    expect(state.version).toBe(5);
    expect(state.snapshot?.settings.auto_accept_host_proposals).toBe(true);

    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "closure.removed",
        session_id: SESSION,
        version: 6,
        closure: { ...closure, removed_at: "2026-12-21T10:01:00Z" },
      },
    });
    expect(state.version).toBe(6);
    expect(state.snapshot?.closures).toEqual([]);
  });

  it("records a declined proposal and keeps it across REST resync", () => {
    let state = stateFromSnapshot(
      makeSnapshot({
        version: 3,
        pending_proposal: makeProposal({ id: "proposal-1" }),
      }),
    );

    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "proposal.updated",
        session_id: SESSION,
        version: 4,
        proposal: makeProposal({
          id: "proposal-1",
          status: "declined",
          decided_at: "2026-12-21T10:00:20Z",
          decided_by: "guest-1",
        }),
      },
    });
    expect(state.snapshot?.pendingProposal).toBeNull();
    expect(state.snapshot?.acceptedProposal).toBeNull();
    expect(state.snapshot?.declinedProposal?.id).toBe("proposal-1");
    expect(state.snapshot?.declinedProposal?.status).toBe("declined");
    expect(state.snapshot?.declinedProposal?.decided_by).toBe("guest-1");

    const resynced = reduceRealtime(state, {
      type: "resync",
      version: 4,
      status: "active",
      hostId: "host-1",
      guestId: "guest-1",
      closures: [],
      pendingProposal: null,
      acceptedProposal: null,
    });
    expect(resynced.snapshot?.pendingProposal).toBeNull();
    expect(resynced.snapshot?.declinedProposal?.id).toBe("proposal-1");

    const freshSnapshot = reduceRealtime(resynced, {
      type: "snapshot",
      message: makeSnapshot({ version: 4 }),
    });
    expect(freshSnapshot.snapshot?.declinedProposal).toBeNull();
  });

  it("clears pending proposals on expired and withdrawn updates", () => {
    for (const status of ["expired", "withdrawn"] as const) {
      const state = stateFromSnapshot(
        makeSnapshot({
          version: 3,
          pending_proposal: makeProposal({ id: "proposal-1" }),
        }),
      );
      const next = reduceRealtime(state, {
        type: "event",
        message: {
          type: "proposal.updated",
          session_id: SESSION,
          version: 4,
          proposal: makeProposal({
            id: "proposal-1",
            status,
            decided_at: "2026-12-21T10:05:00Z",
          }),
        },
      });
      expect(next.snapshot?.pendingProposal).toBeNull();
      expect(next.snapshot?.acceptedProposal).toBeNull();
      expect(next.snapshot?.declinedProposal).toBeNull();
      expect(next.snapshot?.endedProposal?.id).toBe("proposal-1");
      expect(next.snapshot?.endedProposal?.status).toBe(status);
      expect(next.version).toBe(4);
    }
  });

  it("replaces ended-proposal outcomes when a proposal is declined or accepted", () => {
    let state = stateFromSnapshot(
      makeSnapshot({
        version: 3,
        pending_proposal: makeProposal({ id: "proposal-1" }),
      }),
    );
    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "proposal.updated",
        session_id: SESSION,
        version: 4,
        proposal: makeProposal({
          id: "proposal-1",
          status: "expired",
          decided_at: "2026-12-21T10:05:00Z",
        }),
      },
    });
    expect(state.snapshot?.endedProposal?.status).toBe("expired");

    const declined = reduceRealtime(state, {
      type: "event",
      message: {
        type: "proposal.updated",
        session_id: SESSION,
        version: 5,
        proposal: makeProposal({
          id: "proposal-2",
          status: "declined",
          decided_at: "2026-12-21T10:06:00Z",
        }),
      },
    });
    expect(declined.snapshot?.endedProposal).toBeNull();
    expect(declined.snapshot?.declinedProposal?.id).toBe("proposal-2");

    const accepted = reduceRealtime(declined, {
      type: "event",
      message: {
        type: "proposal.updated",
        session_id: SESSION,
        version: 6,
        proposal: makeProposal({
          id: "proposal-3",
          status: "accepted",
          decided_at: "2026-12-21T10:07:00Z",
        }),
      },
    });
    expect(accepted.snapshot?.endedProposal).toBeNull();
    expect(accepted.snapshot?.acceptedProposal?.id).toBe("proposal-3");
    expect(accepted.snapshot?.declinedProposal?.id).toBe("proposal-2");
  });

  it("ignores stale versions and treats duplicate events idempotently", () => {
    const closure = makeClosure({ id: "closure-1" });
    const state = stateFromSnapshot(makeSnapshot({ version: 4 }));

    const stale = reduceRealtime(state, {
      type: "event",
      message: {
        type: "settings.updated",
        session_id: SESSION,
        version: 3,
        settings: { auto_accept_host_proposals: true },
      },
    });
    expect(stale).toBe(state);
    expect(stale.snapshot?.settings.auto_accept_host_proposals).toBe(false);

    const created = reduceRealtime(state, {
      type: "event",
      message: {
        type: "closure.created",
        session_id: SESSION,
        version: 5,
        closure,
      },
    });
    expect(created.snapshot?.closures).toHaveLength(1);

    const duplicate = reduceRealtime(created, {
      type: "event",
      message: {
        type: "closure.created",
        session_id: SESSION,
        version: 5,
        closure,
      },
    });
    expect(duplicate.version).toBe(5);
    expect(duplicate.snapshot?.closures).toHaveLength(1);
    expect(duplicate.snapshot?.closures[0]?.id).toBe("closure-1");
    expect(duplicate.resyncRequired).toBe(false);
  });

  it("applies multiple same-version events from one transaction in order", () => {
    let state = stateFromSnapshot(
      makeSnapshot({
        version: 2,
        pending_proposal: makeProposal({ id: "old", seq: 1 }),
      }),
    );

    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "proposal.updated",
        session_id: SESSION,
        version: 3,
        proposal: makeProposal({ id: "old", seq: 1, status: "superseded" }),
      },
    });
    expect(state.version).toBe(3);
    expect(state.snapshot?.pendingProposal).toBeNull();
    expect(state.snapshot?.endedProposal?.id).toBe("old");
    expect(state.snapshot?.endedProposal?.status).toBe("superseded");

    const replacement = makeProposal({ id: "new", seq: 2, status: "pending" });
    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "proposal.created",
        session_id: SESSION,
        version: 3,
        proposal: replacement,
      },
    });
    expect(state.version).toBe(3);
    expect(state.snapshot?.pendingProposal?.id).toBe("new");
    expect(state.resyncRequired).toBe(false);
  });

  it("flags a version gap without applying the out-of-order event", () => {
    const state = stateFromSnapshot(
      makeSnapshot({
        version: 2,
        pending_proposal: makeProposal({ id: "p1", status: "pending" }),
      }),
    );

    const gapState = reduceRealtime(state, {
      type: "event",
      message: {
        type: "settings.updated",
        session_id: SESSION,
        version: 4,
        settings: { auto_accept_host_proposals: true },
      },
    });

    expect(gapState.resyncRequired).toBe(true);
    expect(gapState.version).toBe(2);
    expect(gapState.snapshot?.settings.auto_accept_host_proposals).toBe(false);
    expect(gapState.snapshot?.pendingProposal?.id).toBe("p1");

    const lateEvent = reduceRealtime(gapState, {
      type: "event",
      message: {
        type: "settings.updated",
        session_id: SESSION,
        version: 3,
        settings: { auto_accept_host_proposals: true },
      },
    });
    expect(lateEvent.resyncRequired).toBe(true);
    expect(lateEvent.version).toBe(2);
    expect(lateEvent.snapshot?.settings.auto_accept_host_proposals).toBe(false);
  });

  it("requires a snapshot or resync before accepting events", () => {
    const withoutSnapshot = reduceRealtime(initialRealtimeState, {
      type: "event",
      message: {
        type: "settings.updated",
        session_id: SESSION,
        version: 1,
        settings: { auto_accept_host_proposals: true },
      },
    });
    expect(withoutSnapshot.snapshot).toBeNull();
    expect(withoutSnapshot.resyncRequired).toBe(true);
  });

  it("replaces state on a fresh reconnect snapshot and never regresses", () => {
    const gapState = reduceRealtime(
      stateFromSnapshot(makeSnapshot({ version: 2 })),
      {
        type: "event",
        message: {
          type: "settings.updated",
          session_id: SESSION,
          version: 5,
          settings: { auto_accept_host_proposals: true },
        },
      },
    );
    expect(gapState.resyncRequired).toBe(true);

    const freshSnapshot = makeSnapshot({
      version: 5,
      closures: [makeClosure({ id: "closure-1" })],
      pending_proposal: makeProposal({ id: "proposal-1" }),
      settings: { auto_accept_host_proposals: false },
    });
    const reconnected = reduceRealtime(gapState, {
      type: "snapshot",
      message: freshSnapshot,
    });
    expect(reconnected.resyncRequired).toBe(false);
    expect(reconnected.version).toBe(5);
    expect(reconnected.snapshot?.version).toBe(5);
    expect(reconnected.snapshot?.closures).toHaveLength(1);
    expect(reconnected.snapshot?.pendingProposal?.id).toBe("proposal-1");
    expect(reconnected.snapshot?.settings.auto_accept_host_proposals).toBe(
      false,
    );

    const staleSnapshot = reduceRealtime(reconnected, {
      type: "snapshot",
      message: makeSnapshot({ version: 4 }),
    });
    expect(staleSnapshot).toBe(reconnected);
  });

  it("clears resyncRequired and updates state from REST resync", () => {
    const gapState: RealtimeState = reduceRealtime(
      stateFromSnapshot(makeSnapshot({ version: 2 })),
      {
        type: "event",
        message: {
          type: "settings.updated",
          session_id: SESSION,
          version: 4,
          settings: { auto_accept_host_proposals: true },
        },
      },
    );

    const resynced = reduceRealtime(gapState, {
      type: "resync",
      version: 4,
      status: "active",
      hostId: "host-1",
      guestId: "guest-1",
      closures: [makeClosure({ id: "closure-1" })],
      pendingProposal: makeProposal({ id: "proposal-1" }),
      acceptedProposal: null,
    });
    expect(resynced.resyncRequired).toBe(false);
    expect(resynced.version).toBe(4);
    expect(resynced.snapshot?.closures).toHaveLength(1);
    expect(resynced.snapshot?.pendingProposal?.id).toBe("proposal-1");

    const staleResync = reduceRealtime(resynced, {
      type: "resync",
      version: 3,
      status: "active",
      hostId: "host-1",
      guestId: "guest-1",
      closures: [],
      pendingProposal: null,
      acceptedProposal: null,
    });
    expect(staleResync).toBe(resynced);
  });

  it("ignores events for another session", () => {
    const state = stateFromSnapshot(makeSnapshot({ version: 1 }));
    const other = reduceRealtime(state, {
      type: "event",
      message: {
        type: "settings.updated",
        session_id: "other-session",
        version: 2,
        settings: { auto_accept_host_proposals: true },
      },
    });
    expect(other).toBe(state);
  });
});
