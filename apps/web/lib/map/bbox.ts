import type { Coordinate } from "@/lib/api/types";

/** Graph metadata bbox order: [min_lat, min_lon, max_lat, max_lon]. */
export type BBox = [number, number, number, number];

export type LngLatBoundsTuple = [[number, number], [number, number]];

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function parseGraphBBox(raw: unknown): BBox | null {
  if (!Array.isArray(raw) || raw.length !== 4) return null;
  if (!raw.every(isFiniteNumber)) return null;
  const [minLat, minLon, maxLat, maxLon] = raw as [number, number, number, number];
  if (minLat > maxLat || minLon > maxLon) return null;
  if (minLat < -90 || maxLat > 90) return null;
  if (minLon < -180 || maxLon > 180) return null;
  return [minLat, minLon, maxLat, maxLon];
}

export function isWithinBBox(point: Coordinate, bbox: BBox): boolean {
  const [minLat, minLon, maxLat, maxLon] = bbox;
  return (
    point.lat >= minLat &&
    point.lat <= maxLat &&
    point.lon >= minLon &&
    point.lon <= maxLon
  );
}

/** Expand the bbox so limited panning has a small margin beyond the graph. */
export function expandBBox(bbox: BBox, marginFraction = 0.2): BBox {
  const [minLat, minLon, maxLat, maxLon] = bbox;
  const latPad = Math.max((maxLat - minLat) * marginFraction, 0.0005);
  const lonPad = Math.max((maxLon - minLon) * marginFraction, 0.0005);
  return [
    Math.max(-90, minLat - latPad),
    Math.max(-180, minLon - lonPad),
    Math.min(90, maxLat + latPad),
    Math.min(180, maxLon + lonPad),
  ];
}

export function bboxToLngLatBounds(bbox: BBox): LngLatBoundsTuple {
  const [minLat, minLon, maxLat, maxLon] = bbox;
  return [
    [minLon, minLat],
    [maxLon, maxLat],
  ];
}

export function bboxCenter(bbox: BBox): Coordinate {
  const [minLat, minLon, maxLat, maxLon] = bbox;
  return {
    lat: (minLat + maxLat) / 2,
    lon: (minLon + maxLon) / 2,
  };
}
