import { describe, expect, it } from "vitest";

import { makeClosure } from "@/test/helpers";

import {
  buildClosuresFeatureCollection,
  buildMarkersFeatureCollection,
  buildRouteFeatureCollection,
  closureToMultiLineFeature,
  coordinateToLngLat,
  coordinatesToLngLat,
  lineFeature,
  markerFeature,
  routeToLineFeature,
} from "./geojson";

// First two points produced by the API's precision-6 encoder:
// (12.9, 77.59) -> (12.901234, -77.593456).
const TWO_POINT_POLYLINE = "_ijrW_~u~rCclA~ts~fH";

describe("geojson conversion", () => {
  it("converts coordinates to [lon, lat] order", () => {
    expect(coordinateToLngLat({ lat: 12.9, lon: 77.59 })).toEqual([
      77.59, 12.9,
    ]);
    expect(
      coordinatesToLngLat([
        { lat: 12.9, lon: 77.59 },
        { lat: 12.901, lon: 77.591 },
      ]),
    ).toEqual([
      [77.59, 12.9],
      [77.591, 12.901],
    ]);
  });

  it("builds a line feature only when there are at least two points", () => {
    expect(lineFeature([])).toBeNull();
    expect(lineFeature([[77.59, 12.9]])).toBeNull();
    const feature = lineFeature(
      [
        [77.59, 12.9],
        [77.591, 12.901],
      ],
      { role: "preview" },
    );
    expect(feature).toEqual({
      type: "Feature",
      properties: { role: "preview" },
      geometry: {
        type: "LineString",
        coordinates: [
          [77.59, 12.9],
          [77.591, 12.901],
        ],
      },
    });
  });

  it("decodes a route polyline into a LineString feature", () => {
    const feature = routeToLineFeature(TWO_POINT_POLYLINE, { role: "route" });
    expect(feature?.geometry.type).toBe("LineString");
    expect(feature?.geometry.coordinates).toHaveLength(2);
    expect(feature?.geometry.coordinates[0]?.[0]).toBeCloseTo(77.59, 5);
    expect(feature?.geometry.coordinates[0]?.[1]).toBeCloseTo(12.9, 5);
    expect(feature?.geometry.coordinates[1]?.[0]).toBeCloseTo(-77.593456, 5);
    expect(feature?.geometry.coordinates[1]?.[1]).toBeCloseTo(12.901234, 5);
    expect(feature?.properties).toEqual({ role: "route" });
  });

  it("returns null for empty or invalid route polylines", () => {
    expect(routeToLineFeature("")).toBeNull();
    expect(routeToLineFeature("!")).toBeNull();
    expect(routeToLineFeature("_ijrW_~u~rC")).toBeNull();
  });

  it("builds a route FeatureCollection", () => {
    expect(buildRouteFeatureCollection(null)).toEqual({
      type: "FeatureCollection",
      features: [],
    });
    expect(buildRouteFeatureCollection("!")).toEqual({
      type: "FeatureCollection",
      features: [],
    });
    const collection = buildRouteFeatureCollection(TWO_POINT_POLYLINE, {
      role: "preview",
    });
    expect(collection.features).toHaveLength(1);
    expect(collection.features[0]?.geometry.type).toBe("LineString");
    expect(collection.features[0]?.properties).toEqual({ role: "preview" });
  });

  it("converts closures into MultiLineString features", () => {
    const closure = makeClosure({
      id: "closure-1",
      label: "Bridge out",
      edge_ids: ["e1", "e2", "e3"],
      edge_polylines: [TWO_POINT_POLYLINE, "", "!"
      ],
    });
    const feature = closureToMultiLineFeature(closure);
    expect(feature?.geometry.type).toBe("MultiLineString");
    expect(feature?.geometry.coordinates).toHaveLength(1);
    expect(feature?.geometry.coordinates[0]).toHaveLength(2);
    expect(feature?.properties).toEqual({
      id: "closure-1",
      label: "Bridge out",
      edgeIds: ["e1", "e2", "e3"],
    });

    const empty = closureToMultiLineFeature(
      makeClosure({ edge_ids: [], edge_polylines: [] }),
    );
    expect(empty).toBeNull();
  });

  it("builds closure and marker FeatureCollections", () => {
    const closures = buildClosuresFeatureCollection([
      makeClosure({
        id: "closure-1",
        edge_ids: ["e1"],
        edge_polylines: [TWO_POINT_POLYLINE],
      }),
      makeClosure({ id: "closure-2", edge_ids: [], edge_polylines: [] }),
    ]);
    expect(closures.features).toHaveLength(1);
    expect(closures.features[0]?.properties?.id).toBe("closure-1");

    expect(markerFeature("origin", { lat: 12.9, lon: 77.59 })).toEqual({
      type: "Feature",
      properties: { id: "origin" },
      geometry: { type: "Point", coordinates: [77.59, 12.9] },
    });
    const markers = buildMarkersFeatureCollection([
      {
        id: "origin",
        point: { lat: 12.9, lon: 77.59 },
        kind: "origin",
      },
      {
        id: "stop-0",
        point: { lat: 12.901, lon: 77.591 },
        kind: "stop",
      },
    ]);
    expect(markers.features).toHaveLength(2);
    expect(markers.features[1]?.properties).toEqual({
      id: "stop-0",
      kind: "stop",
    });
  });
});
