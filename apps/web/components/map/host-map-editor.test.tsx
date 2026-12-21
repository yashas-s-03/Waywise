import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import type {
  ClosureCreateRequest,
  Coordinate,
  GraphInfoResponse,
  ProposalResponse,
  RoutePreviewRequest,
  RoutePreviewResponse,
  SnapResponse,
} from "@/lib/api/types";
import { FAR_SNAP_WARNING } from "@/lib/map/snap";
import { makeClosure, makeProposal } from "@/test/helpers";

import {
  HostMapEditor,
  type HostMapEditorProps,
  type HostMapHandlers,
} from "./host-map-editor";
import type { WaywiseMapProps } from "./waywise-map";

const POLYLINE = "_ijrW_~u~rCclA~ts~fH";

const mapState = vi.hoisted(() => ({
  props: null as WaywiseMapProps | null,
  clickPoint: { lat: 12.9035, lon: 77.594 } as Coordinate,
  markerId: "origin",
}));

vi.mock("./waywise-map", async () => {
  const React = await import("react");
  return {
    WaywiseMap: (props: WaywiseMapProps) => {
      mapState.props = props;
      return React.createElement(
        "div",
        { "data-testid": "mock-waywise-map" },
        React.createElement(
          "button",
          {
            type: "button",
            "data-testid": "mock-map-click",
            onClick: () => props.onMapClick(mapState.clickPoint),
          },
          "mock map click",
        ),
        React.createElement(
          "button",
          {
            type: "button",
            "data-testid": "mock-map-drag",
            onClick: () =>
              props.onMarkerDragEnd?.(mapState.markerId, mapState.clickPoint),
          },
          "mock map drag",
        ),
      );
    },
  };
});

function makeGraphInfo(
  limits: Partial<GraphInfoResponse["limits"]> = {},
): GraphInfoResponse {
  return {
    attribution: "© OpenStreetMap contributors, ODbL",
    bbox: [12.9, 77.59, 12.907, 77.598],
    built_at: "2026-12-21T10:00:00Z",
    directed_edges: 112,
    format_version: 1,
    limits: {
      proposal_note_max_length: 280,
      route_max_blocked_edges: 10,
      route_max_via_points: 2,
      ...limits,
    },
    nodes: 64,
    one_way_share: 0,
    source: "fixture",
  };
}

interface MockHandlers {
  getGraphInfo: ReturnType<typeof vi.fn>;
  previewRoute: ReturnType<typeof vi.fn>;
  snapPoint: ReturnType<typeof vi.fn>;
  createClosure: ReturnType<typeof vi.fn>;
  deleteClosure: ReturnType<typeof vi.fn>;
  sendProposal: ReturnType<typeof vi.fn>;
  withdrawProposal: ReturnType<typeof vi.fn>;
}

function makeHandlers(graphInfo = makeGraphInfo()): MockHandlers {
  return {
    getGraphInfo: vi.fn().mockResolvedValue(graphInfo),
    previewRoute: vi.fn().mockResolvedValue({
      distance_m: 432,
      duration_s: 52.1,
      edge_ids: ["e1", "e2"],
      polyline: POLYLINE,
      snapped_via: [],
    } satisfies RoutePreviewResponse),
    snapPoint: vi.fn().mockResolvedValue({
      edge_distance_m: 5,
      edge_id: "e1",
      edge_polyline: POLYLINE,
      node_distance_m: 2,
      node_id: 1,
      reverse_edge_ids: [],
    } satisfies SnapResponse),
    createClosure: vi.fn().mockResolvedValue(undefined),
    deleteClosure: vi.fn().mockResolvedValue(undefined),
    sendProposal: vi.fn().mockResolvedValue(undefined),
    withdrawProposal: vi.fn().mockResolvedValue(undefined),
  };
}

function makePendingProposal(): ProposalResponse {
  return makeProposal({
    id: "proposal-1",
    result: {
      ...makeProposal().result,
      polyline6: POLYLINE,
      edge_ids: ["e1", "e2"],
      distance_m: 432,
      duration_s: 52.1,
    },
  });
}

function makeEditorProps(
  overrides: Partial<HostMapEditorProps> = {},
): HostMapEditorProps {
  const handlers = overrides.handlers ?? makeHandlers();
  return {
    closures: [],
    pendingProposal: null,
    acceptedProposal: null,
    guestId: "guest-1",
    connection: "live",
    resyncRequired: false,
    handlers: handlers as unknown as HostMapHandlers,
    ...overrides,
  };
}

async function waitForGraphReady(): Promise<void> {
  await waitFor(() => {
    expect(screen.getByLabelText("Note (optional)")).toBeEnabled();
  });
}

async function clickMapAt(point: Coordinate): Promise<void> {
  const user = userEvent.setup();
  mapState.clickPoint = point;
  await user.click(screen.getByTestId("mock-map-click"));
}

async function placeWithTool(
  tool: "Set origin" | "Set destination" | "Add stop",
  point: Coordinate,
): Promise<void> {
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: tool }));
  await clickMapAt(point);
}

beforeEach(() => {
  vi.stubEnv(
    "NEXT_PUBLIC_TILE_URL",
    "https://tiles.example.test/{z}/{x}/{y}.png",
  );
  mapState.props = null;
  mapState.clickPoint = { lat: 12.9035, lon: 77.594 };
  mapState.markerId = "origin";
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("HostMapEditor tools and markers", () => {
  it("toggles aria-pressed tools, places origin/destination/stops from map clicks, and enforces server stop limits", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers(
      makeGraphInfo({ route_max_via_points: 2 }),
    );
    render(
      <HostMapEditor {...makeEditorProps({ handlers: handlers as unknown as HostMapHandlers })} />,
    );
    await waitForGraphReady();

    const originTool = screen.getByRole("button", { name: "Set origin" });
    const destinationTool = screen.getByRole("button", {
      name: "Set destination",
    });
    const stopTool = screen.getByRole("button", { name: "Add stop" });
    const blockTool = screen.getByRole("button", { name: "Block road" });
    for (const tool of [originTool, destinationTool, stopTool, blockTool]) {
      expect(tool).toHaveAttribute("aria-pressed", "false");
    }

    await user.click(originTool);
    expect(originTool).toHaveAttribute("aria-pressed", "true");
    await user.click(originTool);
    expect(originTool).toHaveAttribute("aria-pressed", "false");

    await user.click(originTool);
    await clickMapAt({ lat: 12.9005, lon: 77.5905 });
    expect(originTool).toHaveAttribute("aria-pressed", "false");
    expect(
      mapState.props?.markers.find((marker) => marker.id === "origin"),
    ).toMatchObject({
      kind: "origin",
      point: { lat: 12.9005, lon: 77.5905 },
      draggable: true,
    });

    await placeWithTool("Set destination", { lat: 12.9025, lon: 77.5925 });
    expect(
      mapState.props?.markers.find((marker) => marker.id === "destination"),
    ).toMatchObject({
      kind: "destination",
      point: { lat: 12.9025, lon: 77.5925 },
    });

    await user.click(stopTool);
    expect(stopTool).toHaveAttribute("aria-pressed", "true");
    await clickMapAt({ lat: 12.901, lon: 77.591 });
    expect(
      mapState.props?.markers.filter((marker) => marker.kind === "stop"),
    ).toHaveLength(1);
    expect(stopTool).toHaveAttribute("aria-pressed", "true");
    expect(stopTool).toBeEnabled();

    await clickMapAt({ lat: 12.9015, lon: 77.5915 });
    expect(
      mapState.props?.markers.filter((marker) => marker.kind === "stop"),
    ).toHaveLength(2);
    expect(stopTool).toHaveAttribute("aria-pressed", "false");
    expect(stopTool).toBeDisabled();
    expect(
      screen.getByText("Stops: 2 / 2 (limit from server)"),
    ).toBeInTheDocument();

    // Removing a stop re-enables adding below the server limit.
    await user.click(screen.getByRole("button", { name: "Remove stop 1" }));
    expect(
      mapState.props?.markers.filter((marker) => marker.kind === "stop"),
    ).toHaveLength(1);
    expect(stopTool).toBeEnabled();
    expect(
      screen.getByText("Stops: 1 / 2 (limit from server)"),
    ).toBeInTheDocument();
  });

  it("drags markers and ignores drags outside the map bounds", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers();
    render(<HostMapEditor {...makeEditorProps({ handlers: handlers as unknown as HostMapHandlers })} />);
    await waitForGraphReady();

    await placeWithTool("Set origin", { lat: 12.9005, lon: 77.5905 });
    await placeWithTool("Set destination", { lat: 12.9025, lon: 77.5925 });
    await placeWithTool("Add stop", { lat: 12.901, lon: 77.591 });

    mapState.markerId = "origin";
    mapState.clickPoint = { lat: 12.903, lon: 77.593 };
    await user.click(screen.getByTestId("mock-map-drag"));
    expect(
      mapState.props?.markers.find((marker) => marker.id === "origin")?.point,
    ).toEqual({ lat: 12.903, lon: 77.593 });

    mapState.markerId = "stop-0";
    mapState.clickPoint = { lat: 12.904, lon: 77.594 };
    await user.click(screen.getByTestId("mock-map-drag"));
    expect(
      mapState.props?.markers.find((marker) => marker.id === "stop-0")?.point,
    ).toEqual({ lat: 12.904, lon: 77.594 });

    mapState.clickPoint = { lat: 13.5, lon: 77.594 };
    await user.click(screen.getByTestId("mock-map-drag"));
    expect(screen.getByText(/outside the map area/i)).toBeInTheDocument();
    expect(
      mapState.props?.markers.find((marker) => marker.id === "stop-0")?.point,
    ).toEqual({ lat: 12.904, lon: 77.594 });
  });
});

describe("HostMapEditor closures", () => {
  it("snaps, previews a closure, creates it with label/expiry and deletes closures", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers();
    const editorProps = makeEditorProps({
      handlers: handlers as unknown as HostMapHandlers,
    });
    const { rerender } = render(<HostMapEditor {...editorProps} />);
    await waitForGraphReady();

    const blockTool = screen.getByRole("button", { name: "Block road" });
    await user.click(blockTool);
    expect(blockTool).toHaveAttribute("aria-pressed", "true");
    mapState.clickPoint = { lat: 12.9035, lon: 77.594 };
    await user.click(screen.getByTestId("mock-map-click"));

    await waitFor(() => {
      expect(screen.getByTestId("pending-closure")).toBeInTheDocument();
    });
    expect(handlers.snapPoint).toHaveBeenCalledWith(
      { lat: 12.9035, lon: 77.594 },
      expect.any(AbortSignal),
    );
    const pending = screen.getByTestId("pending-closure");
    expect(within(pending).getByText("Snap distance: 5 m")).toBeInTheDocument();
    expect(
      within(pending).queryByRole("alert"),
    ).not.toBeInTheDocument();
    expect(within(pending).queryByRole("checkbox")).not.toBeInTheDocument();
    expect(
      mapState.props?.lines.find((line) => line.id === "pending-snap-road"),
    ).toMatchObject({ color: "#f59e0b" });

    await user.type(
      within(pending).getByLabelText("Closure label (optional)"),
      "Bridge out",
    );
    await user.selectOptions(
      within(pending).getByLabelText("Closure expiry"),
      "30m",
    );
    const beforeAdd = Date.now();
    await user.click(within(pending).getByRole("button", { name: "Add closure" }));
    await waitFor(() => {
      expect(handlers.createClosure).toHaveBeenCalledTimes(1);
    });
    const closurePayload = handlers.createClosure.mock
      .calls[0]?.[0] as ClosureCreateRequest;
    expect(closurePayload.edge_id).toBe("e1");
    expect(closurePayload.label).toBe("Bridge out");
    expect(Date.parse(closurePayload.expires_at ?? "")).toBeGreaterThanOrEqual(
      beforeAdd + 30 * 60_000 - 1000,
    );
    expect(Date.parse(closurePayload.expires_at ?? "")).toBeLessThanOrEqual(
      Date.now() + 30 * 60_000 + 1000,
    );
    expect(screen.getByText("Road closure added.")).toBeInTheDocument();
    expect(screen.queryByTestId("pending-closure")).not.toBeInTheDocument();

    const closure = makeClosure({
      id: "closure-1",
      label: "Bridge out",
      edge_ids: ["e1"],
      edge_polylines: [POLYLINE],
    });
    rerender(
      <HostMapEditor
        {...editorProps}
        closures={[closure]}
      />,
    );
    expect(
      mapState.props?.lines.find((line) => line.id === "closure-closure-1"),
    ).toMatchObject({ color: "#dc2626" });
    expect(screen.getByText("Bridge out")).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "Remove closure Bridge out" }),
    );
    await waitFor(() => {
      expect(handlers.deleteClosure).toHaveBeenCalledWith("closure-1");
    });
    expect(screen.getByText("Road closure removed.")).toBeInTheDocument();
  });

  it("warns and requires explicit confirmation for far snaps, and rejects out-of-bbox clicks", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers();
    handlers.snapPoint.mockResolvedValueOnce({
      edge_distance_m: 61,
      edge_id: "e-far",
      edge_polyline: POLYLINE,
      node_distance_m: 40,
      node_id: 3,
      reverse_edge_ids: [],
    } satisfies SnapResponse);
    render(<HostMapEditor {...makeEditorProps({ handlers: handlers as unknown as HostMapHandlers })} />);
    await waitForGraphReady();

    await user.click(screen.getByRole("button", { name: "Block road" }));
    await clickMapAt({ lat: 12.9035, lon: 77.594 });

    const pending = await screen.findByTestId("pending-closure");
    expect(within(pending).getByText("Snap distance: 61 m")).toBeInTheDocument();
    expect(within(pending).getByRole("alert")).toHaveTextContent(
      FAR_SNAP_WARNING,
    );
    const confirm = within(pending).getByRole("checkbox", {
      name: /I checked the highlighted road segment is the one I mean/i,
    });
    expect(confirm).not.toBeChecked();
    const addButton = within(pending).getByRole("button", {
      name: "Add closure",
    });
    expect(addButton).toBeDisabled();
    await user.click(addButton);
    expect(handlers.createClosure).not.toHaveBeenCalled();

    await user.click(confirm);
    expect(addButton).toBeEnabled();
    await user.click(addButton);
    await waitFor(() => {
      expect(handlers.createClosure).toHaveBeenCalledWith({
        edge_id: "e-far",
        label: "Blocked road",
        expires_at: null,
      });
    });

    mapState.clickPoint = { lat: 13.5, lon: 77.594 };
    await user.click(screen.getByRole("button", { name: "Block road" }));
    await user.click(screen.getByTestId("mock-map-click"));
    expect(
      await screen.findByText(
        "That point is outside the map area. Pick a point inside the map area.",
      ),
    ).toBeInTheDocument();
    expect(handlers.snapPoint).toHaveBeenCalledTimes(1);
  });
});

describe("HostMapEditor route preview and sending", () => {
  it("debounces preview, shows loading, ignores stale responses, and shows a fresh estimate", async () => {
    const handlers = makeHandlers();
    let resolveFirst!: (value: RoutePreviewResponse) => void;
    const first = new Promise<RoutePreviewResponse>((resolve) => {
      resolveFirst = resolve;
    });
    let firstSignal: AbortSignal | undefined;
    handlers.previewRoute
      .mockImplementationOnce(
        (payload: RoutePreviewRequest, signal?: AbortSignal) => {
          firstSignal = signal;
          return first;
        },
      )
      .mockResolvedValueOnce({
        distance_m: 200,
        duration_s: 20,
        edge_ids: ["fresh"],
        polyline: POLYLINE,
        snapped_via: [],
      } satisfies RoutePreviewResponse);
    render(<HostMapEditor {...makeEditorProps({ handlers: handlers as unknown as HostMapHandlers })} />);
    await waitForGraphReady();

    await placeWithTool("Set origin", { lat: 12.9, lon: 77.59 });
    await placeWithTool("Set destination", { lat: 12.9, lon: 77.594 });
    expect(handlers.previewRoute).not.toHaveBeenCalled();

    await waitFor(
      () => {
        expect(handlers.previewRoute).toHaveBeenCalledTimes(1);
      },
      { timeout: 2000 },
    );
    expect(handlers.previewRoute.mock.calls[0]?.[0]).toEqual({
      origin: { lat: 12.9, lon: 77.59 },
      destination: { lat: 12.9, lon: 77.594 },
      via_points: [],
      blocked_edge_ids: [],
      use_closures: true,
    });
    expect(screen.getByText("Calculating route preview…")).toBeInTheDocument();

    await placeWithTool("Set destination", { lat: 12.9, lon: 77.595 });
    await waitFor(
      () => {
        expect(handlers.previewRoute).toHaveBeenCalledTimes(2);
      },
      { timeout: 2000 },
    );
    expect(firstSignal?.aborted).toBe(true);
    expect(
      await screen.findByText(/Preview route · Estimate: 200 m · 20 s/),
    ).toBeInTheDocument();

    await act(async () => {
      resolveFirst({
        distance_m: 999,
        duration_s: 999,
        edge_ids: ["stale"],
        polyline: POLYLINE,
        snapped_via: [],
      });
      await Promise.resolve();
    });
    expect(screen.getByText(/Preview route · Estimate: 200 m · 20 s/)).toBeInTheDocument();
    expect(screen.queryByText(/999 m/)).not.toBeInTheDocument();
    expect(
      screen.getByTestId("map-route-state"),
    ).toHaveAttribute("data-preview-edge-ids", "fresh");
  });

  it("maps typed preview errors to clear messages", async () => {
    const handlers = makeHandlers();
    handlers.previewRoute.mockRejectedValue(
      new ApiError(422, "no_route", "No route"),
    );
    render(<HostMapEditor {...makeEditorProps({ handlers: handlers as unknown as HostMapHandlers })} />);
    await waitForGraphReady();

    await placeWithTool("Set origin", { lat: 12.9, lon: 77.59 });
    await placeWithTool("Set destination", { lat: 12.9, lon: 77.594 });

    expect(
      await screen.findByText(
        "No route found between these points with the current closures. Try another point or remove a closure.",
        {},
        { timeout: 2000 },
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByTestId("map-route-state"),
    ).toHaveAttribute("data-preview-status", "error");
  });

  it("explains missing guest, disables Send and Block while reconnecting with reason, and sends points only", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers(
      makeGraphInfo({ proposal_note_max_length: 280 }),
    );
    const baseProps = makeEditorProps({
      handlers: handlers as unknown as HostMapHandlers,
      guestId: null,
    });
    const { rerender } = render(<HostMapEditor {...baseProps} />);
    await waitForGraphReady();

    const note = screen.getByLabelText("Note (optional)");
    expect(note).toHaveAttribute("maxLength", "280");
    expect(
      screen.getByText("0 / 280 characters (limit from server)"),
    ).toBeInTheDocument();
    await user.type(note, "Ring road");
    expect(
      screen.getByText("9 / 280 characters (limit from server)"),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText("Origin latitude"), "12.9");
    await user.type(screen.getByLabelText("Origin longitude"), "77.59");
    await user.type(screen.getByLabelText("Destination latitude"), "12.902");
    await user.type(screen.getByLabelText("Destination longitude"), "77.592");

    const noGuestReason =
      "No guest has joined yet. Share the invite link; you can send a proposal once they join.";
    expect(screen.getByText(noGuestReason)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send to guest" })).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Send to guest" }),
    ).toHaveAccessibleDescription(noGuestReason);
    expect(screen.getByRole("button", { name: "Block road" })).toBeEnabled();

    rerender(
      <HostMapEditor
        {...baseProps}
        guestId="guest-1"
        connection="reconnecting"
      />,
    );
    const reconnectReason =
      "Reconnecting: road blocking and sending proposals are disabled until the live connection returns.";
    expect(screen.getByText(reconnectReason)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send to guest" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Block road" })).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Send to guest" }),
    ).toHaveAccessibleDescription(reconnectReason);
    expect(
      screen.getByRole("button", { name: "Block road" }),
    ).toHaveAccessibleDescription(reconnectReason);

    rerender(<HostMapEditor {...baseProps} guestId="guest-1" />);
    const send = screen.getByRole("button", { name: "Send to guest" });
    expect(send).toBeEnabled();
    expect(screen.getByRole("button", { name: "Block road" })).toBeEnabled();

    await user.click(screen.getByRole("button", { name: "Add stop" }));
    await clickMapAt({ lat: 12.901, lon: 77.591 });
    await user.click(send);
    await waitFor(() => {
      expect(handlers.sendProposal).toHaveBeenCalledWith({
        origin: { lat: 12.9, lon: 77.59 },
        destination: { lat: 12.902, lon: 77.592 },
        stops: [{ lat: 12.901, lon: 77.591 }],
        note: "Ring road",
      });
    });
    expect(screen.getByText("Proposal sent.")).toBeInTheDocument();
  });

  it("uses the server note limit, withdraws pending proposals, and draws accepted routes distinctly", async () => {
    const user = userEvent.setup();
    const handlers = makeHandlers(
      makeGraphInfo({ proposal_note_max_length: 12 }),
    );
    const pending = makePendingProposal();
    const accepted = makeProposal({
      id: "accepted-1",
      status: "accepted",
      note: "Agreed route",
      result: {
        ...makeProposal().result,
        polyline6: POLYLINE,
        edge_ids: ["a1", "a2"],
        distance_m: 500,
        duration_s: 60,
      },
    });
    const closure = makeClosure({
      id: "closure-1",
      label: "Bridge out",
      edge_ids: ["e1"],
      edge_polylines: [POLYLINE],
    });
    const props = makeEditorProps({
      handlers: handlers as unknown as HostMapHandlers,
      closures: [closure],
      pendingProposal: pending,
      acceptedProposal: accepted,
    });
    const { rerender } = render(<HostMapEditor {...props} />);
    await waitForGraphReady();

    const note = screen.getByLabelText("Note (optional)");
    expect(note).toHaveAttribute("maxLength", "12");
    expect(
      screen.getByText("0 / 12 characters (limit from server)"),
    ).toBeInTheDocument();

    const lines = mapState.props?.lines ?? [];
    expect(lines.find((line) => line.id === "closure-closure-1")).toMatchObject(
      { color: "#dc2626" },
    );
    expect(
      lines.find((line) => line.id === "pending-proposal-route"),
    ).toMatchObject({ color: "#7c3aed" });
    const acceptedLine = lines.find(
      (line) => line.id === "accepted-route",
    );
    expect(acceptedLine).toMatchObject({ color: "#15803d", width: 7 });
    expect(acceptedLine?.color).not.toBe(
      lines.find((line) => line.id === "pending-proposal-route")?.color,
    );

    expect(screen.getByText("Current agreed route")).toBeInTheDocument();
    expect(
      screen.getByText(/Pending proposal · Estimate: 432 m · 52 s/),
    ).toBeInTheDocument();
    expect(
      screen.getByTestId("map-route-state"),
    ).toHaveAttribute("data-accepted-edge-ids", "a1,a2");

    await user.click(screen.getByRole("button", { name: "Withdraw" }));
    await waitFor(() => {
      expect(handlers.withdrawProposal).toHaveBeenCalledWith("proposal-1");
    });
    expect(screen.getByText("Proposal withdrawn.")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Remove closure Bridge out" }),
    );
    await waitFor(() => {
      expect(handlers.deleteClosure).toHaveBeenCalledWith("closure-1");
    });

    rerender(
      <HostMapEditor
        {...props}
        connection="reconnecting"
      />,
    );
    const reconnectReason =
      "Reconnecting: road blocking and sending proposals are disabled until the live connection returns.";
    expect(screen.getByRole("button", { name: "Withdraw" })).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Withdraw" }),
    ).toHaveAccessibleDescription(reconnectReason);
    expect(
      screen.getByRole("button", { name: "Remove closure Bridge out" }),
    ).toBeDisabled();
  });
});
