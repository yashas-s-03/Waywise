import { describe, expect, it } from "vitest";

import { decodePolyline6, tryDecodePolyline6 } from "./polyline6";

// Encoded by the API's encode_polyline(..., precision=6) helper.
const SAMPLE = "_ijrW_~u~rCclA~ts~fHblA_us~fH";

describe("decodePolyline6", () => {
  it("decodes a precision-6 polyline in lat/lon order", () => {
    const points = decodePolyline6(SAMPLE);
    expect(points).toHaveLength(3);
    expect(points[0]?.lat).toBeCloseTo(12.9, 6);
    expect(points[0]?.lon).toBeCloseTo(77.59, 6);
    expect(points[1]?.lat).toBeCloseTo(12.901234, 6);
    expect(points[1]?.lon).toBeCloseTo(-77.593456, 6);
    expect(points[2]?.lat).toBeCloseTo(12.9, 6);
    expect(points[2]?.lon).toBeCloseTo(77.59, 6);
  });

  it("decodes a single-point polyline", () => {
    const points = decodePolyline6("_ijrW_~u~rC");
    expect(points).toEqual([{ lat: 12.9, lon: 77.59 }]);
  });

  it("rejects truncated or invalid polyline text", () => {
    expect(() => decodePolyline6("_")).toThrow("Truncated polyline");
    expect(() => decodePolyline6("!")).toThrow("Invalid polyline character");
    expect(() => decodePolyline6(SAMPLE.slice(0, -1))).toThrow(
      "Truncated polyline",
    );
  });
});

describe("tryDecodePolyline6", () => {
  it("returns null for empty, invalid, or single-point input", () => {
    expect(tryDecodePolyline6("")).toBeNull();
    expect(tryDecodePolyline6("!")).toBeNull();
    expect(tryDecodePolyline6("_ijrW_~u~rC")).toBeNull();
  });

  it("returns decoded coordinates for valid geometry", () => {
    const points = tryDecodePolyline6(SAMPLE);
    expect(points).toHaveLength(3);
    expect(points?.[0]).toEqual({
      lat: expect.closeTo(12.9, 6),
      lon: expect.closeTo(77.59, 6),
    });
  });
});
