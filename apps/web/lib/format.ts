export function formatDistance(distanceM: number): string {
  if (!Number.isFinite(distanceM) || distanceM < 0) return "unknown distance";
  if (distanceM < 1000) return `${Math.round(distanceM)} m`;
  return `${(distanceM / 1000).toFixed(1)} km`;
}

export function formatDuration(durationS: number): string {
  if (!Number.isFinite(durationS) || durationS < 0) return "unknown time";
  if (durationS < 60) return `${Math.round(durationS)} s`;
  return `${Math.round(durationS / 60)} min`;
}

/** Server-computed route distance/duration are estimates, not a promise. */
export function formatEstimate(distanceM: number, durationS: number): string {
  return `Estimate: ${formatDistance(distanceM)} · ${formatDuration(durationS)}`;
}

export function formatExpiry(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat("en", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}
