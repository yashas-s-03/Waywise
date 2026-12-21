"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";

import type {
  ClosureCreateRequest,
  ClosureResponse,
  Coordinate,
  GraphInfoResponse,
  ProposalResponse,
  RoutePreviewRequest,
  RoutePreviewResponse,
  SnapResponse,
} from "@/lib/api/types";
import { formatEstimate, formatExpiry } from "@/lib/format";
import { parseGraphBBox, isWithinBBox, type BBox } from "@/lib/map/bbox";
import {
  closureToMultiLineFeature,
  routeToLineFeature,
} from "@/lib/map/geojson";
import {
  buildRouteRequest,
  LatestRequestGate,
  ROUTE_PREVIEW_DEBOUNCE_MS,
  routeErrorMessage,
} from "@/lib/map/preview";
import {
  CLOSURE_EXPIRY_OPTIONS,
  closureExpiresAt,
  normalizeClosureLabel,
  requiresSnapConfirmation,
  snapDistanceLabel,
  snapWarningForDistance,
  type ClosureExpiryChoice,
} from "@/lib/map/snap";
import {
  getTileConfig,
  type ResolvedTileConfig,
} from "@/lib/map/tile-config";
import {
  canAddStop,
  editorReducer,
  initialEditorState,
} from "@/lib/map/tools";
import type { ConnectionStatus } from "@/lib/realtime/connection";

import { WaywiseMap, type MapLine, type MapMarker } from "./waywise-map";

export interface HostMapInput {
  origin: Coordinate;
  destination: Coordinate;
  stops: Coordinate[];
  note: string;
}

export interface HostMapHandlers {
  getGraphInfo: () => Promise<GraphInfoResponse>;
  previewRoute: (
    payload: RoutePreviewRequest,
    signal?: AbortSignal,
  ) => Promise<RoutePreviewResponse>;
  snapPoint: (
    coordinate: Coordinate,
    signal?: AbortSignal,
  ) => Promise<SnapResponse>;
  createClosure: (payload: ClosureCreateRequest) => Promise<void>;
  deleteClosure: (closureId: string) => Promise<void>;
  sendProposal: (input: HostMapInput) => Promise<void>;
  withdrawProposal: (proposalId: string) => Promise<void>;
}

export interface HostMapEditorProps {
  closures: ClosureResponse[];
  pendingProposal: ProposalResponse | null;
  acceptedProposal: ProposalResponse | null;
  guestId: string | null;
  connection: ConnectionStatus;
  resyncRequired: boolean;
  handlers: HostMapHandlers;
}

type GraphState =
  | { status: "loading" }
  | { status: "ready"; info: GraphInfoResponse; bbox: BBox }
  | { status: "error"; message: string };

type PreviewState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "success"; data: RoutePreviewResponse }
  | { status: "error"; message: string };

interface PendingSnap {
  snap: SnapResponse;
  label: string;
  expiry: ClosureExpiryChoice;
  confirmedFar: boolean;
}

function parseNumberStrict(raw: string): number | null {
  if (raw.trim() === "") return null;
  const value = Number(raw);
  return Number.isFinite(value) ? value : null;
}

function validCoordinate(latRaw: string, lonRaw: string): Coordinate | null {
  const lat = parseNumberStrict(latRaw);
  const lon = parseNumberStrict(lonRaw);
  if (lat === null || lon === null) return null;
  if (lat < -90 || lat > 90 || lon < -180 || lon > 180) return null;
  return { lat, lon };
}

function sameCoordinate(
  left: Coordinate | null,
  right: Coordinate | null,
): boolean {
  if (left === null || right === null) return left === right;
  return left.lat === right.lat && left.lon === right.lon;
}

function formatCoordinateInput(value: number): string {
  return String(value);
}

function isAbortError(error: unknown): boolean {
  return (
    error instanceof DOMException && error.name === "AbortError"
  );
}

export function HostMapEditor({
  closures,
  pendingProposal,
  acceptedProposal,
  guestId,
  connection,
  resyncRequired,
  handlers,
}: HostMapEditorProps) {
  const isLive = connection === "live" && !resyncRequired;
  const liveBlockReason = !isLive
    ? connection === "reconnecting" || connection === "connecting"
      ? "Reconnecting: road blocking and sending proposals are disabled until the live connection returns."
      : "Not live: road blocking and sending proposals are disabled until the live connection returns."
    : null;
  const noGuestReason = !guestId
    ? "No guest has joined yet. Share the invite link; you can send a proposal once they join."
    : null;

  const tileConfig: ResolvedTileConfig = getTileConfig();
  const [graph, setGraph] = useState<GraphState>({ status: "loading" });
  const [editor, dispatch] = useReducer(editorReducer, initialEditorState);
  const [originLatText, setOriginLatText] = useState("");
  const [originLonText, setOriginLonText] = useState("");
  const [destinationLatText, setDestinationLatText] = useState("");
  const [destinationLonText, setDestinationLonText] = useState("");
  const [coordsOpen, setCoordsOpen] = useState(true);
  const [mapMessage, setMapMessage] = useState<string | null>(null);
  const [preview, setPreview] = useState<PreviewState>({ status: "idle" });
  const [snapLoading, setSnapLoading] = useState(false);
  const [pendingSnap, setPendingSnap] = useState<PendingSnap | null>(null);
  const [closureBusy, setClosureBusy] = useState(false);
  const [closureError, setClosureError] = useState<string | null>(null);
  const [deletingClosureId, setDeletingClosureId] = useState<string | null>(
    null,
  );
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [mapLoadError, setMapLoadError] = useState<string | null>(null);

  const handlersRef = useRef(handlers);
  handlersRef.current = handlers;
  const previewGateRef = useRef(new LatestRequestGate());
  const snapGateRef = useRef(new LatestRequestGate());
  const snapControllerRef = useRef<AbortController | null>(null);

  const loadGraphInfo = useCallback(async () => {
    setGraph({ status: "loading" });
    try {
      const info = await handlersRef.current.getGraphInfo();
      const bbox = parseGraphBBox(info.bbox);
      if (!bbox) {
        setGraph({
          status: "error",
          message: "The server returned invalid map bounds.",
        });
        return;
      }
      setGraph({ status: "ready", info, bbox });
    } catch (error) {
      setGraph({
        status: "error",
        message:
          error instanceof Error && error.message
            ? error.message
            : "Could not load map information from the server.",
      });
    }
  }, []);

  useEffect(() => {
    void loadGraphInfo();
  }, [loadGraphInfo]);

  useEffect(() => {
    return () => {
      snapControllerRef.current?.abort();
      previewGateRef.current.invalidate();
      snapGateRef.current.invalidate();
    };
  }, []);

  useEffect(() => {
    const current = validCoordinate(originLatText, originLonText);
    if (!sameCoordinate(current, editor.origin)) {
      setOriginLatText(
        editor.origin ? formatCoordinateInput(editor.origin.lat) : "",
      );
      setOriginLonText(
        editor.origin ? formatCoordinateInput(editor.origin.lon) : "",
      );
    }
  }, [editor.origin, originLatText, originLonText]);

  useEffect(() => {
    const current = validCoordinate(destinationLatText, destinationLonText);
    if (!sameCoordinate(current, editor.destination)) {
      setDestinationLatText(
        editor.destination
          ? formatCoordinateInput(editor.destination.lat)
          : "",
      );
      setDestinationLonText(
        editor.destination
          ? formatCoordinateInput(editor.destination.lon)
          : "",
      );
    }
  }, [editor.destination, destinationLatText, destinationLonText]);

  const routePointsReady =
    editor.origin !== null && editor.destination !== null;

  useEffect(() => {
    const gate = previewGateRef.current;
    if (!editor.origin || !editor.destination) {
      gate.invalidate();
      setPreview({ status: "idle" });
      return;
    }
    const origin = editor.origin;
    const destination = editor.destination;
    const stops = editor.stops;
    const controller = new AbortController();
    const token = gate.begin();
    const timer = setTimeout(() => {
      setPreview({ status: "loading" });
      handlersRef.current
        .previewRoute(
          buildRouteRequest(origin, destination, stops),
          controller.signal,
        )
        .then((data) => {
          if (!gate.isLatest(token)) return;
          setPreview({ status: "success", data });
        })
        .catch((error: unknown) => {
          if (isAbortError(error)) return;
          if (!gate.isLatest(token)) return;
          setPreview({ status: "error", message: routeErrorMessage(error) });
        });
    }, ROUTE_PREVIEW_DEBOUNCE_MS);

    return () => {
      clearTimeout(timer);
      controller.abort();
      gate.invalidate();
    };
  }, [editor.origin, editor.destination, editor.stops, closures]);

  const limitStops =
    graph.status === "ready"
      ? graph.info.limits.route_max_via_points
      : null;
  const maxNoteLength =
    graph.status === "ready"
      ? graph.info.limits.proposal_note_max_length
      : null;
  const addStopDisabled =
    graph.status !== "ready" ||
    limitStops === null ||
    !canAddStop(editor, limitStops);

  async function handleMapClick(coordinate: Coordinate): Promise<void> {
    setMapMessage(null);
    if (graph.status !== "ready") return;
    if (!isWithinBBox(coordinate, graph.bbox)) {
      setMapMessage(
        "That point is outside the map area. Pick a point inside the map area.",
      );
      return;
    }
    const tool = editor.tool;
    if (tool === "block") {
      if (!isLive) return;
      if (snapLoading) return;
      dispatch({ type: "clear-tool" });
      await beginSnap(coordinate);
      return;
    }
    if (tool === "stop") {
      if (!canAddStop(editor, graph.info.limits.route_max_via_points)) {
        setMapMessage(
          `Stop limit reached (${graph.info.limits.route_max_via_points} stops).`,
        );
        return;
      }
    }
    dispatch({
      type: "click-map",
      coordinate,
      maxStops: graph.info.limits.route_max_via_points,
    });
  }

  async function beginSnap(coordinate: Coordinate): Promise<void> {
    const gate = snapGateRef.current;
    snapControllerRef.current?.abort();
    const controller = new AbortController();
    snapControllerRef.current = controller;
    const token = gate.begin();
    setSnapLoading(true);
    setClosureError(null);
    setPendingSnap(null);
    try {
      const snap = await handlersRef.current.snapPoint(
        coordinate,
        controller.signal,
      );
      if (!gate.isLatest(token)) return;
      setPendingSnap({
        snap,
        label: "",
        expiry: "none",
        confirmedFar: false,
      });
    } catch (error) {
      if (isAbortError(error)) return;
      if (!gate.isLatest(token)) return;
      setClosureError(routeErrorMessage(error));
    } finally {
      if (gate.isLatest(token)) setSnapLoading(false);
    }
  }

  function handleMarkerDragEnd(
    markerId: string,
    coordinate: Coordinate,
  ): void {
    if (graph.status !== "ready") return;
    if (!isWithinBBox(coordinate, graph.bbox)) {
      setMapMessage(
        "That point is outside the map area. Pick a point inside the map area.",
      );
      return;
    }
    setMapMessage(null);
    if (markerId === "origin") {
      dispatch({ type: "drag-origin", coordinate });
      return;
    }
    if (markerId === "destination") {
      dispatch({ type: "drag-destination", coordinate });
      return;
    }
    if (markerId.startsWith("stop-")) {
      const index = Number(markerId.slice("stop-".length));
      if (Number.isInteger(index)) {
        dispatch({ type: "drag-stop", index, coordinate });
      }
    }
  }

  async function handleAddClosure(): Promise<void> {
    if (!pendingSnap) return;
    if (!isLive) return;
    if (requiresSnapConfirmation(pendingSnap.snap) && !pendingSnap.confirmedFar) {
      return;
    }
    setClosureBusy(true);
    setClosureError(null);
    setNotice(null);
    try {
      await handlersRef.current.createClosure({
        edge_id: pendingSnap.snap.edge_id,
        label: normalizeClosureLabel(pendingSnap.label),
        expires_at: closureExpiresAt(pendingSnap.expiry),
      });
      setPendingSnap(null);
      setNotice("Road closure added.");
    } catch (error) {
      setClosureError(routeErrorMessage(error));
    } finally {
      setClosureBusy(false);
    }
  }

  async function handleDeleteClosure(closureId: string): Promise<void> {
    if (!isLive) return;
    setDeletingClosureId(closureId);
    setClosureError(null);
    setNotice(null);
    try {
      await handlersRef.current.deleteClosure(closureId);
      setNotice("Road closure removed.");
    } catch (error) {
      setClosureError(routeErrorMessage(error));
    } finally {
      setDeletingClosureId(null);
    }
  }

  async function handleSendProposal(): Promise<void> {
    setActionError(null);
    setNotice(null);
    if (!editor.origin || !editor.destination) {
      setActionError("Set an origin and a destination before sending a proposal.");
      return;
    }
    if (!isLive || !guestId) return;
    setSending(true);
    try {
      await handlersRef.current.sendProposal({
        origin: editor.origin,
        destination: editor.destination,
        stops: editor.stops,
        note: note.trim(),
      });
      setNotice("Proposal sent.");
    } catch (error) {
      setActionError(routeErrorMessage(error));
    } finally {
      setSending(false);
    }
  }

  async function handleWithdraw(proposalId: string): Promise<void> {
    if (!isLive) return;
    setWithdrawing(true);
    setActionError(null);
    setNotice(null);
    try {
      await handlersRef.current.withdrawProposal(proposalId);
      setNotice("Proposal withdrawn.");
    } catch (error) {
      setActionError(routeErrorMessage(error));
    } finally {
      setWithdrawing(false);
    }
  }

  const markers = useMemo<MapMarker[]>(() => {
    const list: MapMarker[] = [];
    if (editor.origin) {
      list.push({
        id: "origin",
        point: editor.origin,
        kind: "origin",
        label: "Origin marker",
        draggable: true,
      });
    }
    if (editor.destination) {
      list.push({
        id: "destination",
        point: editor.destination,
        kind: "destination",
        label: "Destination marker",
        draggable: true,
      });
    }
    editor.stops.forEach((stop, index) => {
      list.push({
        id: `stop-${index}`,
        point: stop,
        kind: "stop",
        label: `Stop ${index + 1} marker`,
        draggable: true,
      });
    });
    return list;
  }, [editor.origin, editor.destination, editor.stops]);

  const lines = useMemo<MapLine[]>(() => {
    const list: MapLine[] = [];
    for (const closure of closures) {
      const feature = closureToMultiLineFeature(closure);
      if (feature) {
        list.push({
          id: `closure-${closure.id}`,
          feature,
          color: "#dc2626",
          width: 5,
        });
      }
    }
    if (preview.status === "success") {
      const feature = routeToLineFeature(preview.data.polyline, {
        role: "preview",
      });
      if (feature) {
        list.push({
          id: "preview-route",
          feature,
          color: "#2563eb",
          width: 5,
        });
      }
    }
    if (pendingProposal) {
      const feature = routeToLineFeature(pendingProposal.result.polyline6, {
        role: "pending-proposal",
      });
      if (feature) {
        list.push({
          id: "pending-proposal-route",
          feature,
          color: "#7c3aed",
          width: 4,
          dasharray: [1, 1],
        });
      }
    }
    if (acceptedProposal) {
      const feature = routeToLineFeature(acceptedProposal.result.polyline6, {
        role: "accepted",
      });
      if (feature) {
        list.push({
          id: "accepted-route",
          feature,
          color: "#15803d",
          width: 7,
        });
      }
    }
    if (pendingSnap) {
      const feature = routeToLineFeature(pendingSnap.snap.edge_polyline, {
        role: "pending-snap",
      });
      if (feature) {
        list.push({
          id: "pending-snap-road",
          feature,
          color: "#f59e0b",
          width: 7,
        });
      }
    }
    return list;
  }, [acceptedProposal, closures, pendingProposal, pendingSnap, preview]);

  const farWarning = pendingSnap
    ? snapWarningForDistance(pendingSnap.snap.edge_distance_m)
    : null;
  const snapNeedsConfirm = pendingSnap
    ? requiresSnapConfirmation(pendingSnap.snap)
    : false;
  const confirmDisabled =
    !pendingSnap ||
    !isLive ||
    closureBusy ||
    (snapNeedsConfirm && !pendingSnap.confirmedFar);
  const removeDisabled = !isLive || deletingClosureId !== null;

  const sendDisabled =
    !editor.origin ||
    !editor.destination ||
    !isLive ||
    !guestId ||
    graph.status !== "ready" ||
    sending;

  const sendDescriptionIds = [
    liveBlockReason ? "map-live-reason" : null,
    noGuestReason ? "map-no-guest-reason" : null,
  ]
    .filter(Boolean)
    .join(" ");

  const previewEdgeIds =
    preview.status === "success" ? preview.data.edge_ids.join(",") : "";

  return (
    <section
      aria-labelledby="host-map-heading"
      className="space-y-4 rounded-xl border border-slate-200 bg-white p-4"
    >
      <div>
        <h2 id="host-map-heading" className="text-lg font-semibold">
          Host map
        </h2>
        <p className="mt-1 text-sm text-slate-700">
          Plan the route on the map. Distances and durations are server
          estimates, not a promise. Map data attribution appears in the footer.
        </p>
      </div>

      {liveBlockReason ? (
        <p
          id="map-live-reason"
          role="status"
          className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950"
        >
          {liveBlockReason}
        </p>
      ) : null}
      {noGuestReason ? (
        <p
          id="map-no-guest-reason"
          role="status"
          className="rounded-lg border border-sky-300 bg-sky-50 px-3 py-2 text-sm text-sky-950"
        >
          {noGuestReason}
        </p>
      ) : null}
      {actionError ? (
        <p
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-950"
        >
          {actionError}
        </p>
      ) : null}
      {notice ? (
        <p
          role="status"
          className="rounded-lg border border-sky-300 bg-sky-50 px-3 py-2 text-sm text-sky-950"
        >
          {notice}
        </p>
      ) : null}

      <div className="flex flex-wrap gap-2" role="toolbar" aria-label="Map tools">
        <button
          type="button"
          aria-pressed={editor.tool === "origin"}
          onClick={() => dispatch({ type: "select-tool", tool: "origin" })}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium aria-pressed:bg-sky-700 aria-pressed:text-white"
        >
          Set origin
        </button>
        <button
          type="button"
          aria-pressed={editor.tool === "destination"}
          onClick={() =>
            dispatch({ type: "select-tool", tool: "destination" })
          }
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium aria-pressed:bg-sky-700 aria-pressed:text-white"
        >
          Set destination
        </button>
        <button
          type="button"
          aria-pressed={editor.tool === "stop"}
          disabled={addStopDisabled}
          onClick={() => dispatch({ type: "select-tool", tool: "stop" })}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium aria-pressed:bg-sky-700 aria-pressed:text-white disabled:cursor-not-allowed disabled:opacity-50"
        >
          Add stop
        </button>
        <button
          type="button"
          aria-pressed={editor.tool === "block"}
          disabled={!isLive || graph.status !== "ready" || snapLoading}
          aria-describedby={liveBlockReason ? "map-live-reason" : undefined}
          onClick={() => dispatch({ type: "select-tool", tool: "block" })}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium aria-pressed:bg-red-700 aria-pressed:text-white disabled:cursor-not-allowed disabled:opacity-50"
        >
          Block road
        </button>
        <button
          type="button"
          disabled={editor.stops.length === 0 && !editor.origin && !editor.destination}
          onClick={() => {
            dispatch({ type: "reset" });
            setPendingSnap(null);
            setClosureError(null);
            setMapMessage(null);
          }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50"
        >
          Clear map
        </button>
      </div>
      {limitStops !== null ? (
        <p className="text-xs text-slate-600">
          Stops: {editor.stops.length} / {limitStops} (limit from server)
        </p>
      ) : null}

      <div className="overflow-hidden rounded-lg border border-slate-300">
        {graph.status === "loading" ? (
          <p role="status" className="p-6 text-sm text-slate-700">
            Loading map…
          </p>
        ) : graph.status === "error" ? (
          <div className="space-y-2 p-4">
            <p role="alert" className="text-sm text-red-900">
              Could not load the map: {graph.message}
            </p>
            <button
              type="button"
              onClick={() => void loadGraphInfo()}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium"
            >
              Retry map
            </button>
          </div>
        ) : !tileConfig.ok ? (
          <p role="alert" className="p-4 text-sm text-red-900">
            The map is not configured: {tileConfig.error}
          </p>
        ) : (
          <div className="h-[420px] w-full">
            <WaywiseMap
              bbox={graph.bbox}
              tileUrl={tileConfig.url}
              attribution={tileConfig.attribution}
              markers={markers}
              lines={lines}
              onMapClick={(coordinate) => void handleMapClick(coordinate)}
              onMarkerDragEnd={handleMarkerDragEnd}
              onMapError={(message) => setMapLoadError(message)}
              testId="host-map"
            />
            {mapLoadError ? (
              <p role="alert" className="p-2 text-sm text-red-900">
                {mapLoadError}
              </p>
            ) : null}
          </div>
        )}
      </div>
      <div
        data-testid="map-route-state"
        data-preview-status={preview.status}
        data-preview-edge-ids={previewEdgeIds}
        data-accepted-edge-ids={
          acceptedProposal ? acceptedProposal.result.edge_ids.join(",") : ""
        }
        data-closure-count={closures.length}
        className="sr-only"
      />
      {mapMessage ? (
        <p
          role="status"
          className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950"
        >
          {mapMessage}
        </p>
      ) : null}
      {snapLoading ? (
        <p role="status" className="text-sm text-slate-700">
          Finding the nearest road…
        </p>
      ) : null}

      {pendingSnap ? (
        <div
          data-testid="pending-closure"
          className="space-y-3 rounded-lg border border-amber-300 bg-amber-50 p-3"
        >
          <h3 className="font-semibold">New road closure</h3>
          <p className="text-sm text-slate-800">
            {snapDistanceLabel(pendingSnap.snap.edge_distance_m)}
          </p>
          {farWarning ? (
            <p role="alert" className="text-sm font-medium text-red-900">
              {farWarning}
            </p>
          ) : null}
          {snapNeedsConfirm ? (
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                checked={pendingSnap.confirmedFar}
                onChange={(event) =>
                  setPendingSnap({
                    ...pendingSnap,
                    confirmedFar: event.target.checked,
                  })
                }
                className="mt-0.5 h-4 w-4"
              />
              I checked the highlighted road segment is the one I mean.
            </label>
          ) : null}
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label
                htmlFor="closure-label"
                className="block text-sm font-medium"
              >
                Closure label (optional)
              </label>
              <input
                id="closure-label"
                type="text"
                maxLength={80}
                value={pendingSnap.label}
                onChange={(event) =>
                  setPendingSnap({ ...pendingSnap, label: event.target.value })
                }
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
              />
            </div>
            <div className="space-y-1">
              <label
                htmlFor="closure-expiry"
                className="block text-sm font-medium"
              >
                Closure expiry
              </label>
              <select
                id="closure-expiry"
                value={pendingSnap.expiry}
                onChange={(event) =>
                  setPendingSnap({
                    ...pendingSnap,
                    expiry: event.target.value as ClosureExpiryChoice,
                  })
                }
                className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-base"
              >
                {CLOSURE_EXPIRY_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {closureError ? (
            <p role="alert" className="text-sm text-red-900">
              {closureError}
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={confirmDisabled}
              aria-describedby={liveBlockReason ? "map-live-reason" : undefined}
              onClick={() => void handleAddClosure()}
              className="rounded-lg bg-red-700 px-4 py-2 font-medium text-white hover:bg-red-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Add closure
            </button>
            <button
              type="button"
              onClick={() => {
                setPendingSnap(null);
                setClosureError(null);
              }}
              className="rounded-lg border border-slate-300 bg-white px-4 py-2 font-medium"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      {closureError && !pendingSnap ? (
        <p role="alert" className="text-sm text-red-900">
          {closureError}
        </p>
      ) : null}

      <div className="space-y-2">
        <h3 className="font-semibold">Active closures</h3>
        {closures.length === 0 ? (
          <p className="text-sm text-slate-700">No active closures.</p>
        ) : (
          <ul className="space-y-2">
            {closures.map((closure) => (
              <li
                key={closure.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2"
              >
                <div>
                  <p className="font-medium">{closure.label}</p>
                  <p className="text-sm text-slate-700">
                    Blocks {closure.edge_ids.length} directed edge
                    {closure.edge_ids.length === 1 ? "" : "s"} ·{" "}
                    {closure.expires_at
                      ? `Expires ${formatExpiry(closure.expires_at)}`
                      : "No expiry"}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={removeDisabled}
                  aria-label={`Remove closure ${closure.label}`}
                  aria-describedby={liveBlockReason ? "map-live-reason" : undefined}
                  onClick={() => void handleDeleteClosure(closure.id)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="space-y-2 rounded-lg border border-slate-200 p-3">
        <h3 className="font-semibold">Route preview</h3>
        {!routePointsReady ? (
          <p className="text-sm text-slate-700">
            Set an origin and a destination to preview a route.
          </p>
        ) : preview.status === "loading" ? (
          <p role="status" className="text-sm text-slate-700">
            Calculating route preview…
          </p>
        ) : preview.status === "error" ? (
          <p role="alert" className="text-sm text-red-900">
            {preview.message}
          </p>
        ) : preview.status === "success" ? (
          <p className="text-sm font-medium text-slate-900">
            Preview route ·{" "}
            {formatEstimate(preview.data.distance_m, preview.data.duration_s)}
          </p>
        ) : (
          <p className="text-sm text-slate-700">
            Route preview will appear when both points are inside the map area.
          </p>
        )}
        {pendingProposal ? (
          <div className="mt-3 space-y-2 rounded-lg border border-violet-300 bg-violet-50 p-3">
            <p className="font-medium">
              Pending proposal ·{" "}
              {formatEstimate(
                pendingProposal.result.distance_m,
                pendingProposal.result.duration_s,
              )}
            </p>
            <button
              type="button"
              disabled={!isLive || withdrawing}
              aria-describedby={liveBlockReason ? "map-live-reason" : undefined}
              onClick={() => void handleWithdraw(pendingProposal.id)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50"
            >
              Withdraw
            </button>
          </div>
        ) : null}
        {acceptedProposal ? (
          <div
            data-testid="accepted-route-legend"
            className="mt-3 flex flex-wrap items-center gap-2 rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2 text-sm text-emerald-950"
          >
            <span
              aria-hidden="true"
              className="inline-block h-1.5 w-6 rounded bg-emerald-700"
            />
            <span className="font-medium">Current agreed route</span>
            <span>
              {formatEstimate(
                acceptedProposal.result.distance_m,
                acceptedProposal.result.duration_s,
              )}
            </span>
          </div>
        ) : null}
      </div>

      <details
        open={coordsOpen}
        onToggle={(event) => setCoordsOpen(event.currentTarget.open)}
        className="rounded-lg border border-slate-200 p-3"
      >
        <summary className="cursor-pointer font-medium">
          Enter coordinates
        </summary>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <label htmlFor="origin-lat" className="block text-sm font-medium">
              Origin latitude
            </label>
            <input
              id="origin-lat"
              name="origin-lat"
              type="number"
              step="any"
              min={-90}
              max={90}
              inputMode="decimal"
              value={originLatText}
              onChange={(event) => {
                const value = event.target.value;
                setOriginLatText(value);
                dispatch({
                  type: "set-origin",
                  coordinate: validCoordinate(value, originLonText),
                });
              }}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="origin-lon" className="block text-sm font-medium">
              Origin longitude
            </label>
            <input
              id="origin-lon"
              name="origin-lon"
              type="number"
              step="any"
              min={-180}
              max={180}
              inputMode="decimal"
              value={originLonText}
              onChange={(event) => {
                const value = event.target.value;
                setOriginLonText(value);
                dispatch({
                  type: "set-origin",
                  coordinate: validCoordinate(originLatText, value),
                });
              }}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
            />
          </div>
          <div className="space-y-1">
            <label
              htmlFor="destination-lat"
              className="block text-sm font-medium"
            >
              Destination latitude
            </label>
            <input
              id="destination-lat"
              name="destination-lat"
              type="number"
              step="any"
              min={-90}
              max={90}
              inputMode="decimal"
              value={destinationLatText}
              onChange={(event) => {
                const value = event.target.value;
                setDestinationLatText(value);
                dispatch({
                  type: "set-destination",
                  coordinate: validCoordinate(value, destinationLonText),
                });
              }}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
            />
          </div>
          <div className="space-y-1">
            <label
              htmlFor="destination-lon"
              className="block text-sm font-medium"
            >
              Destination longitude
            </label>
            <input
              id="destination-lon"
              name="destination-lon"
              type="number"
              step="any"
              min={-180}
              max={180}
              inputMode="decimal"
              value={destinationLonText}
              onChange={(event) => {
                const value = event.target.value;
                setDestinationLonText(value);
                dispatch({
                  type: "set-destination",
                  coordinate: validCoordinate(destinationLatText, value),
                });
              }}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
            />
          </div>
        </div>
      </details>

      {editor.stops.length > 0 ? (
        <div className="space-y-1">
          <h3 className="font-semibold">Stops</h3>
          <ol className="space-y-1">
            {editor.stops.map((stop, index) => (
              <li
                key={`${index}-${stop.lat}-${stop.lon}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm"
              >
                <span>
                  Stop {index + 1}: {stop.lat.toFixed(5)}, {stop.lon.toFixed(5)}
                </span>
                <button
                  type="button"
                  aria-label={`Remove stop ${index + 1}`}
                  onClick={() => dispatch({ type: "remove-stop", index })}
                  className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm"
                >
                  Remove
                </button>
              </li>
            ))}
          </ol>
        </div>
      ) : null}

      <div className="space-y-2 rounded-lg border border-slate-200 p-3">
        <label htmlFor="proposal-note" className="block text-sm font-medium">
          Note (optional)
        </label>
        <input
          id="proposal-note"
          name="proposal-note"
          type="text"
          maxLength={maxNoteLength ?? undefined}
          value={note}
          onChange={(event) => setNote(event.target.value)}
          disabled={graph.status !== "ready"}
          className="w-full rounded-lg border border-slate-300 px-3 py-2 text-base"
        />
        {maxNoteLength !== null ? (
          <p className="text-xs text-slate-600">
            {note.length} / {maxNoteLength} characters (limit from server)
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={sendDisabled}
            aria-describedby={sendDescriptionIds || undefined}
            onClick={() => void handleSendProposal()}
            className="rounded-lg bg-sky-700 px-4 py-2 font-medium text-white hover:bg-sky-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            Send to guest
          </button>
          <button
            type="button"
            disabled={sendDisabled}
            aria-describedby={sendDescriptionIds || undefined}
            onClick={() => void handleSendProposal()}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 font-medium disabled:cursor-not-allowed disabled:opacity-50"
          >
            Create proposal
          </button>
        </div>
      </div>
    </section>
  );
}
