import type { Coordinate } from "@/lib/api/types";

function decodeValue(
  encoded: string,
  start: number,
): { value: number; nextIndex: number } {
  let result = 0;
  let shift = 0;
  let index = start;
  while (true) {
    if (index >= encoded.length) {
      throw new Error("Truncated polyline");
    }
    const byte = encoded.charCodeAt(index) - 63;
    index += 1;
    if (byte < 0) {
      throw new Error("Invalid polyline character");
    }
    result |= (byte & 0x1f) << shift;
    shift += 5;
    if (byte < 0x20) break;
  }
  const value = result & 1 ? ~(result >> 1) : result >> 1;
  return { value, nextIndex: index };
}

/**
 * Decode a precision-6 Google polyline (the format the API emits for routes,
 * closure edge geometry, and snap geometry) into {lat, lon} points.
 */
export function decodePolyline6(encoded: string): Coordinate[] {
  const factor = 1_000_000;
  const points: Coordinate[] = [];
  let index = 0;
  let lat = 0;
  let lon = 0;
  while (index < encoded.length) {
    const decodedLat = decodeValue(encoded, index);
    index = decodedLat.nextIndex;
    if (index >= encoded.length) {
      throw new Error("Truncated polyline");
    }
    const decodedLon = decodeValue(encoded, index);
    index = decodedLon.nextIndex;
    lat += decodedLat.value;
    lon += decodedLon.value;
    points.push({ lat: lat / factor, lon: lon / factor });
  }
  return points;
}

export function tryDecodePolyline6(encoded: string): Coordinate[] | null {
  if (!encoded) return null;
  try {
    const points = decodePolyline6(encoded);
    return points.length >= 2 ? points : null;
  } catch {
    return null;
  }
}
