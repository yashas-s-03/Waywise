export const FAR_SNAP_THRESHOLD_M = 60;
export const FAR_SNAP_WARNING =
  "This click was far from any road; check the highlighted segment is the one you mean.";

export type ClosureExpiryChoice = "none" | "30m" | "1h" | "2h";

export interface ClosureExpiryOption {
  value: ClosureExpiryChoice;
  label: string;
  minutes: number | null;
}

export const CLOSURE_EXPIRY_OPTIONS: ClosureExpiryOption[] = [
  { value: "none", label: "No expiry", minutes: null },
  { value: "30m", label: "30 minutes", minutes: 30 },
  { value: "1h", label: "1 hour", minutes: 60 },
  { value: "2h", label: "2 hours", minutes: 120 },
];

export const DEFAULT_CLOSURE_LABEL = "Blocked road";

/** A snap farther than 60 m needs an explicit far-click check by the host. */
export function isFarSnap(edgeDistanceM: number): boolean {
  return Number.isFinite(edgeDistanceM) && edgeDistanceM > FAR_SNAP_THRESHOLD_M;
}

export function snapWarningForDistance(edgeDistanceM: number): string | null {
  return isFarSnap(edgeDistanceM) ? FAR_SNAP_WARNING : null;
}

/**
 * Whether creating a closure from this snap needs the host's explicit
 * far-click confirmation before it is sent to the server.
 */
export function requiresSnapConfirmation(snap: {
  edge_distance_m: number;
}): boolean {
  return isFarSnap(snap.edge_distance_m);
}

export function snapDistanceLabel(edgeDistanceM: number): string {
  const rounded = Number.isFinite(edgeDistanceM)
    ? Math.round(edgeDistanceM)
    : 0;
  return `Snap distance: ${rounded} m`;
}

export function normalizeClosureLabel(raw: string): string {
  const trimmed = raw.trim();
  return trimmed ? trimmed.slice(0, 80) : DEFAULT_CLOSURE_LABEL;
}

export function closureExpiresAt(
  choice: ClosureExpiryChoice,
  nowMs: number = Date.now(),
): string | null {
  const option = CLOSURE_EXPIRY_OPTIONS.find((item) => item.value === choice);
  if (!option || option.minutes === null) return null;
  return new Date(nowMs + option.minutes * 60_000).toISOString();
}
