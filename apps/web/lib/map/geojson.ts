import type {
  Feature,
  FeatureCollection,
  LineString,
  MultiLineString,
  Point,
} from "geojson";

import type { ClosureResponse, Coordinate } from "@/lib/api/types";

import { tryDecodePolyline6 } from "./polyline6";

export type LngLat = [number, number];

export function coordinateToLngLat(point: Coordinate): LngLat {
  return [point.lon, point.lat];
}

export function coordinatesToLngLat(points: Coordinate[]): LngLat[] {
  return points.map(coordinateToLngLat);
}

export function lineFeature(
  coordinates: LngLat[],
  properties: Record<string, unknown> = {},
): Feature<LineString> | null {
  if (coordinates.length < 2) return null;
  return {
    type: "Feature",
    properties,
    geometry: {
      type: "LineString",
      coordinates,
    },
  };
}

export function routeToLineFeature(
  polyline6: string,
  properties: Record<string, unknown> = {},
): Feature<LineString> | null {
  const points = tryDecodePolyline6(polyline6);
  if (!points) return null;
  return lineFeature(coordinatesToLngLat(points), properties);
}

export function closureToMultiLineFeature(
  closure: Pick<
    ClosureResponse,
    "id" | "label" | "edge_ids" | "edge_polylines"
  >,
): Feature<MultiLineString> | null {
  const lines: LngLat[][] = [];
  const count = Math.min(closure.edge_ids.length, closure.edge_polylines.length);
  for (let index = 0; index < count; index += 1) {
    const polyline = closure.edge_polylines[index];
    if (!polyline) continue;
    const points = tryDecodePolyline6(polyline);
    if (!points) continue;
    lines.push(coordinatesToLngLat(points));
  }
  if (lines.length === 0) return null;
  return {
    type: "Feature",
    properties: {
      id: closure.id,
      label: closure.label,
      edgeIds: closure.edge_ids,
    },
    geometry: {
      type: "MultiLineString",
      coordinates: lines,
    },
  };
}

export function buildRouteFeatureCollection(
  polyline6: string | null | undefined,
  properties: Record<string, unknown> = {},
): FeatureCollection<LineString> {
  const feature = polyline6 ? routeToLineFeature(polyline6, properties) : null;
  return {
    type: "FeatureCollection",
    features: feature ? [feature] : [],
  };
}

export function buildClosuresFeatureCollection(
  closures: Pick<
    ClosureResponse,
    "id" | "label" | "edge_ids" | "edge_polylines"
  >[],
): FeatureCollection<MultiLineString> {
  const features: Feature<MultiLineString>[] = [];
  for (const closure of closures) {
    const feature = closureToMultiLineFeature(closure);
    if (feature) features.push(feature);
  }
  return { type: "FeatureCollection", features };
}

export function markerFeature(
  id: string,
  point: Coordinate,
  properties: Record<string, unknown> = {},
): Feature<Point> {
  return {
    type: "Feature",
    properties: { id, ...properties },
    geometry: {
      type: "Point",
      coordinates: coordinateToLngLat(point),
    },
  };
}

export function buildMarkersFeatureCollection(
  markers: { id: string; point: Coordinate; kind: string }[],
): FeatureCollection<Point> {
  return {
    type: "FeatureCollection",
    features: markers.map((marker) =>
      markerFeature(marker.id, marker.point, { kind: marker.kind }),
    ),
  };
}
