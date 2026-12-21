import { describe, expect, it } from "vitest";

import {
  CLOSURE_EXPIRY_OPTIONS,
  DEFAULT_CLOSURE_LABEL,
  FAR_SNAP_THRESHOLD_M,
  FAR_SNAP_WARNING,
  closureExpiresAt,
  isFarSnap,
  normalizeClosureLabel,
  requiresSnapConfirmation,
  snapDistanceLabel,
  snapWarningForDistance,
} from "./snap";

describe("far snap warning threshold", () => {
  it("uses a 60 m threshold and requires strict excess", () => {
    expect(FAR_SNAP_THRESHOLD_M).toBe(60);
    expect(isFarSnap(0)).toBe(false);
    expect(isFarSnap(60)).toBe(false);
    expect(isFarSnap(60.0001)).toBe(true);
    expect(isFarSnap(61)).toBe(true);
    expect(isFarSnap(Number.POSITIVE_INFINITY)).toBe(false);
    expect(isFarSnap(Number.NaN)).toBe(false);
  });

  it("returns the exact warning only past the threshold", () => {
    expect(FAR_SNAP_WARNING).toBe(
      "This click was far from any road; check the highlighted segment is the one you mean.",
    );
    expect(snapWarningForDistance(60)).toBeNull();
    expect(snapWarningForDistance(25.4)).toBeNull();
    expect(snapWarningForDistance(60.5)).toBe(FAR_SNAP_WARNING);
  });

  it("requires explicit confirmation for snaps past the threshold", () => {
    expect(requiresSnapConfirmation({ edge_distance_m: 12 })).toBe(false);
    expect(requiresSnapConfirmation({ edge_distance_m: 60 })).toBe(false);
    expect(requiresSnapConfirmation({ edge_distance_m: 60.1 })).toBe(true);
  });

  it("formats a snap distance label", () => {
    expect(snapDistanceLabel(0)).toBe("Snap distance: 0 m");
    expect(snapDistanceLabel(12.4)).toBe("Snap distance: 12 m");
    expect(snapDistanceLabel(61.7)).toBe("Snap distance: 62 m");
    expect(snapDistanceLabel(Number.NaN)).toBe("Snap distance: 0 m");
  });
});

describe("closure defaults and expiry", () => {
  it("offers no expiry, 30 minutes, 1 hour, and 2 hours", () => {
    expect(CLOSURE_EXPIRY_OPTIONS.map((option) => option.value)).toEqual([
      "none",
      "30m",
      "1h",
      "2h",
    ]);
    expect(CLOSURE_EXPIRY_OPTIONS.map((option) => option.minutes)).toEqual([
      null,
      30,
      60,
      120,
    ]);
  });

  it("computes expires_at from the chosen option and now", () => {
    const now = Date.parse("2026-12-21T10:00:00.000Z");
    expect(closureExpiresAt("none", now)).toBeNull();
    expect(closureExpiresAt("30m", now)).toBe("2026-12-21T10:30:00.000Z");
    expect(closureExpiresAt("1h", now)).toBe("2026-12-21T11:00:00.000Z");
    expect(closureExpiresAt("2h", now)).toBe("2026-12-21T12:00:00.000Z");
    expect(closureExpiresAt("unknown" as "none", now)).toBeNull();
  });

  it("normalizes closure labels with the default and an 80-char cap", () => {
    expect(normalizeClosureLabel("")).toBe(DEFAULT_CLOSURE_LABEL);
    expect(normalizeClosureLabel("   ")).toBe(DEFAULT_CLOSURE_LABEL);
    expect(DEFAULT_CLOSURE_LABEL).toBe("Blocked road");
    expect(normalizeClosureLabel("  Bridge out  ")).toBe("Bridge out");
    expect(normalizeClosureLabel("x".repeat(100))).toHaveLength(80);
  });
});
