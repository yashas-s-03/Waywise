import { describe, expect, it } from "vitest";

import {
  bboxCenter,
  bboxToLngLatBounds,
  expandBBox,
  isWithinBBox,
  parseGraphBBox,
} from "./bbox";

const BBOX = [12.9, 77.59, 12.907, 77.598] as const;

describe("parseGraphBBox", () => {
  it("accepts a finite, ordered [minLat, minLon, maxLat, maxLon] array", () => {
    expect(parseGraphBBox([...BBOX])).toEqual([...BBOX]);
  });

  it("rejects malformed, reversed, or out-of-range bounds", () => {
    expect(parseGraphBBox(null)).toBeNull();
    expect(parseGraphBBox([1, 2, 3])).toBeNull();
    expect(parseGraphBBox([1, 2, 3, 4, 5])).toBeNull();
    expect(parseGraphBBox([12.9, 77.59, Number.NaN, 77.598])).toBeNull();
    expect(parseGraphBBox([12.9, 77.59, Infinity, 77.598])).toBeNull();
    expect(parseGraphBBox(["12.9", 77.59, 12.907, 77.598])).toBeNull();
    expect(parseGraphBBox([12.907, 77.59, 12.9, 77.598])).toBeNull();
    expect(parseGraphBBox([12.9, 77.598, 12.907, 77.59])).toBeNull();
    expect(parseGraphBBox([-91, 77.59, 12.907, 77.598])).toBeNull();
    expect(parseGraphBBox([12.9, 77.59, 12.907, 181])).toBeNull();
  });
});

describe("bbox helpers", () => {
  it("checks point containment including the boundary", () => {
    expect(isWithinBBox({ lat: 12.9035, lon: 77.594 }, [...BBOX])).toBe(true);
    expect(isWithinBBox({ lat: 12.9, lon: 77.59 }, [...BBOX])).toBe(true);
    expect(isWithinBBox({ lat: 12.907, lon: 77.598 }, [...BBOX])).toBe(true);
    expect(isWithinBBox({ lat: 12.8999, lon: 77.594 }, [...BBOX])).toBe(false);
    expect(isWithinBBox({ lat: 12.9035, lon: 77.5981 }, [...BBOX])).toBe(false);
  });

  it("expands bounds by a margin with a minimum pad", () => {
    const expanded = expandBBox([...BBOX], 0.2);
    expect(expanded[0]).toBeCloseTo(12.8986, 10);
    expect(expanded[1]).toBeCloseTo(77.5884, 10);
    expect(expanded[2]).toBeCloseTo(12.9084, 10);
    expect(expanded[3]).toBeCloseTo(77.5996, 10);

    const tiny = expandBBox([12.9, 77.59, 12.9, 77.59], 0.2);
    expect(tiny[0]).toBeCloseTo(12.8995, 10);
    expect(tiny[1]).toBeCloseTo(77.5895, 10);
    expect(tiny[2]).toBeCloseTo(12.9005, 10);
    expect(tiny[3]).toBeCloseTo(77.5905, 10);
  });

  it("clamps expansion to valid latitude/longitude ranges", () => {
    const pole = expandBBox([-90, -180, 90, 180], 0.2);
    expect(pole).toEqual([-90, -180, 90, 180]);
  });

  it("converts to MapLibre LngLat bounds and center", () => {
    expect(bboxToLngLatBounds([...BBOX])).toEqual([
      [77.59, 12.9],
      [77.598, 12.907],
    ]);
    const center = bboxCenter([...BBOX]);
    expect(center.lat).toBeCloseTo(12.9035, 10);
    expect(center.lon).toBeCloseTo(77.594, 10);
  });
});
