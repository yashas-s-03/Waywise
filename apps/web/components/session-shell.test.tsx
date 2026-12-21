import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  makeClosure,
  makeProposal,
  makeSnapshot,
  stateFromSnapshot,
} from "@/test/helpers";
import type { ProposalResponse } from "@/lib/api/types";
import { reduceRealtime } from "@/lib/realtime/reducer";

import {
  SessionShell,
  type SessionActionHandlers,
  type SessionShellProps,
} from "./session-shell";

vi.mock("@/components/map/waywise-map", () => ({
  WaywiseMap: () => <div data-testid="host-map" />,
}));

const graphInfo = {
  attribution: "© OpenStreetMap contributors, ODbL",
  bbox: [12.9, 77.59, 12.907, 77.598],
  built_at: "2026-12-21T10:00:00Z",
  directed_edges: 112,
  format_version: 1,
  limits: {
    proposal_note_max_length: 280,
    route_max_blocked_edges: 10,
    route_max_via_points: 5,
  },
  nodes: 64,
  one_way_share: 0,
  source: "fixture",
};

function makeHandlers(): SessionActionHandlers & {
  hostMap: {
    getGraphInfo: ReturnType<typeof vi.fn>;
    previewRoute: ReturnType<typeof vi.fn>;
    snapPoint: ReturnType<typeof vi.fn>;
    createClosure: ReturnType<typeof vi.fn>;
    deleteClosure: ReturnType<typeof vi.fn>;
    sendProposal: ReturnType<typeof vi.fn>;
    withdrawProposal: ReturnType<typeof vi.fn>;
  };
} {
  return {
    acceptProposal: vi.fn().mockResolvedValue(undefined),
    declineProposal: vi.fn().mockResolvedValue(undefined),
    setAutoAccept: vi.fn().mockResolvedValue(undefined),
    leaveSession: vi.fn(),
    hostMap: {
      getGraphInfo: vi.fn().mockResolvedValue(graphInfo),
      previewRoute: vi.fn().mockResolvedValue({
        distance_m: 432,
        duration_s: 52.1,
        edge_ids: ["e1", "e2"],
        polyline: "",
        snapped_via: [],
      }),
      snapPoint: vi.fn().mockResolvedValue({
        edge_distance_m: 5,
        edge_id: "e1",
        edge_polyline: "",
        node_distance_m: 2,
        node_id: 1,
        reverse_edge_ids: [],
      }),
      createClosure: vi.fn().mockResolvedValue(undefined),
      deleteClosure: vi.fn().mockResolvedValue(undefined),
      sendProposal: vi.fn().mockResolvedValue(undefined),
      withdrawProposal: vi.fn().mockResolvedValue(undefined),
    },
  };
}

function makeProps(
  overrides: Partial<SessionShellProps> = {},
): SessionShellProps {
  const snapshot = {
    version: 3,
    closures: [makeClosure({ id: "closure-1", label: "Bridge out" })],
    pending_proposal: makeProposal({
      id: "proposal-1",
      note: "Take the ring road",
      result: { ...makeProposal().result, distance_m: 432, duration_s: 52.1 },
    }),
    accepted_proposal: null,
    settings: { auto_accept_host_proposals: false },
  };
  return {
    sessionId: "session-1",
    role: "guest",
    state: stateFromSnapshot({ ...makeSnapshotDefaults(), ...snapshot }),
    connection: "live",
    connectionError: null,
    handlers: makeHandlers(),
    ...overrides,
  };
}

function makeSnapshotDefaults() {
  return {
    type: "snapshot" as const,
    session_id: "session-1",
    status: "active",
    version: 1,
    host_id: "host-1",
    guest_id: "guest-1",
    closures: [],
    pending_proposal: null,
    accepted_proposal: null,
    settings: { auto_accept_host_proposals: false },
  };
}

describe("SessionShell guest decisions", () => {
  it("lets the guest accept or decline the pending proposal", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers();
    render(<SessionShell {...makeProps({ handlers })} />);

    expect(screen.getByText("You are the guest")).toBeInTheDocument();
    expect(screen.getByText(/Take the ring road/)).toBeInTheDocument();
    expect(screen.getByText(/Estimate: 432 m/)).toBeInTheDocument();
    expect(screen.getByText(/52 s/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Accept" }));
    await waitFor(() => {
      expect(handlers.acceptProposal).toHaveBeenCalledWith("proposal-1");
    });

    await user.click(screen.getByRole("button", { name: "Decline" }));
    await waitFor(() => {
      expect(handlers.declineProposal).toHaveBeenCalledWith("proposal-1");
    });
  });

  it("keeps auto-accept off by default and warns when it is enabled", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers();
    const { rerender } = render(
      <SessionShell {...makeProps({ handlers })} />,
    );

    const checkbox = screen.getByRole("checkbox", {
      name: /auto-accept new host proposals/i,
    });
    expect(checkbox).not.toBeChecked();
    expect(screen.queryByText(/accepted automatically/i)).not.toBeInTheDocument();

    await user.click(checkbox);
    expect(handlers.setAutoAccept).toHaveBeenCalledWith(true);

    rerender(
      <SessionShell
        {...makeProps({
          handlers,
          state: stateFromSnapshot({
            ...makeSnapshotDefaults(),
            settings: { auto_accept_host_proposals: true },
          }),
        })}
      />,
    );
    expect(checkbox).toBeChecked();
    expect(screen.getByRole("alert")).toHaveTextContent(
      /accepted automatically without you reviewing/i,
    );
  });

  it("disables decisions and marks state stale when not live", () => {
    const props = makeProps({
      connection: "reconnecting",
      connectionError: null,
    });
    const { rerender } = render(<SessionShell {...props} />);

    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Decline" })).toBeDisabled();
    expect(screen.getByRole("checkbox")).toBeDisabled();
    expect(screen.getByText(/This state is not live/i)).toBeInTheDocument();
    expect(screen.getByText("Reconnecting")).toBeInTheDocument();

    rerender(<SessionShell {...makeProps()} />);
    expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled();
  });

  it("shows a stale-state banner while resync is required", () => {
    const liveProps = makeProps();
    render(
      <SessionShell
        {...liveProps}
        state={{ ...liveProps.state, resyncRequired: true }}
      />,
    );
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
    expect(screen.getByText(/This state is not live/i)).toBeInTheDocument();
  });

  it("shows the declined proposal to the host", () => {
    let state = stateFromSnapshot(
      makeSnapshot({
        version: 3,
        pending_proposal: makeProposal({
          id: "proposal-1",
          note: "Take the ring road",
        }),
      }),
    );
    state = reduceRealtime(state, {
      type: "event",
      message: {
        type: "proposal.updated",
        session_id: "session-1",
        version: 4,
        proposal: makeProposal({
          id: "proposal-1",
          note: "Take the ring road",
          status: "declined",
          decided_at: "2026-12-21T10:00:20Z",
          decided_by: "guest-1",
        }),
      },
    });
    render(
      <SessionShell
        {...makeProps({ role: "host", state, handlers: makeHandlers() })}
      />,
    );

    expect(screen.getByText("You are the host")).toBeInTheDocument();
    const declinedHeading = screen.getByRole("heading", {
      name: "Declined proposal",
    });
    const declinedSection = declinedHeading.closest("section");
    expect(declinedSection).not.toBeNull();
    expect(
      within(declinedSection as HTMLElement).getByText(/Take the ring road/),
    ).toBeInTheDocument();
    expect(
      within(declinedSection as HTMLElement).getByText(/^Declined (?!proposal)/),
    ).toBeInTheDocument();
    expect(
      within(declinedSection as HTMLElement).getByText(/Estimate: 432 m/),
    ).toBeInTheDocument();
    expect(screen.getByText("No pending proposal.")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Accept" }),
    ).not.toBeInTheDocument();
  });

  it("shows live expired, withdrawn, and superseded proposal outcomes", () => {
    let state = stateFromSnapshot(
      makeSnapshot({
        version: 3,
        pending_proposal: makeProposal({ id: "proposal-1", note: "First" }),
      }),
    );
    const makeUpdate = (version: number, proposal: ProposalResponse) =>
      reduceRealtime(state, {
        type: "event",
        message: {
          type: "proposal.updated",
          session_id: "session-1",
          version,
          proposal,
        },
      });

    state = makeUpdate(
      4,
      makeProposal({
        id: "proposal-1",
        status: "expired",
        decided_at: "2026-12-21T10:05:00Z",
      }),
    );
    const { rerender } = render(
      <SessionShell
        {...makeProps({ role: "host", state, handlers: makeHandlers() })}
      />,
    );
    expect(
      screen.getByText("The last pending proposal expired."),
    ).toBeInTheDocument();

    state = makeUpdate(
      5,
      makeProposal({
        id: "proposal-1",
        status: "withdrawn",
        decided_at: "2026-12-21T10:06:00Z",
      }),
    );
    rerender(
      <SessionShell
        {...makeProps({ role: "host", state, handlers: makeHandlers() })}
      />,
    );
    expect(
      screen.getByText("The last pending proposal was withdrawn."),
    ).toBeInTheDocument();

    let superseding = stateFromSnapshot(
      makeSnapshot({
        version: 3,
        pending_proposal: makeProposal({ id: "old", seq: 1, note: "Old" }),
      }),
    );
    superseding = reduceRealtime(superseding, {
      type: "event",
      message: {
        type: "proposal.updated",
        session_id: "session-1",
        version: 4,
        proposal: makeProposal({ id: "old", seq: 1, status: "superseded" }),
      },
    });
    superseding = reduceRealtime(superseding, {
      type: "event",
      message: {
        type: "proposal.created",
        session_id: "session-1",
        version: 4,
        proposal: makeProposal({
          id: "new",
          seq: 2,
          note: "Newest",
          status: "pending",
        }),
      },
    });
    rerender(
      <SessionShell
        {...makeProps({
          role: "host",
          state: superseding,
          handlers: makeHandlers(),
        })}
      />,
    );
    expect(screen.getByText(/Newest/)).toBeInTheDocument();
    expect(
      screen.getByText(
        "The previous pending proposal was superseded by a newer proposal.",
      ),
    ).toBeInTheDocument();
  });

  it("shows a visible Sign out on this device action with a warning and invokes the handler", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers();
    render(<SessionShell {...makeProps({ handlers })} />);

    const signOut = screen.getByRole("button", {
      name: "Sign out on this device",
    });
    expect(signOut).toBeVisible();
    expect(signOut).toHaveAccessibleDescription(
      "This device cannot get back into the session afterwards.",
    );
    await user.click(signOut);
    expect(handlers.leaveSession).toHaveBeenCalledTimes(1);
  });

  it("lets the host create a proposal and does not show guest controls", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers();
    render(
      <SessionShell
        {...makeProps({
          role: "host",
          handlers,
          state: stateFromSnapshot(makeSnapshotDefaults()),
        })}
      />,
    );

    expect(screen.getByText("You are the host")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Accept" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Host map" })).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByLabelText("Note (optional)")).toBeEnabled();
    });
    await user.type(screen.getByLabelText("Origin latitude"), "12.9");
    await user.type(screen.getByLabelText("Origin longitude"), "77.59");
    await user.type(screen.getByLabelText("Destination latitude"), "12.902");
    await user.type(screen.getByLabelText("Destination longitude"), "77.592");
    await user.type(screen.getByLabelText("Note (optional)"), "Ring road");
    await user.click(screen.getByRole("button", { name: "Create proposal" }));

    await waitFor(() => {
      expect(handlers.hostMap.sendProposal).toHaveBeenCalledWith({
        origin: { lat: 12.9, lon: 77.59 },
        destination: { lat: 12.902, lon: 77.592 },
        stops: [],
        note: "Ring road",
      });
    });
  });
});
