import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/errors";

import {
  LatestRequestGate,
  buildProposalInput,
  buildRouteRequest,
  routeErrorMessage,
} from "./preview";

const ORIGIN = { lat: 12.9, lon: 77.59 };
const DESTINATION = { lat: 12.902, lon: 77.592 };
const STOPS = [{ lat: 12.901, lon: 77.591 }];

describe("route preview request builders", () => {
  it("shares the preview request shape with server-evaluated closures", () => {
    expect(buildRouteRequest(ORIGIN, DESTINATION, STOPS)).toEqual({
      origin: ORIGIN,
      destination: DESTINATION,
      via_points: STOPS,
      blocked_edge_ids: [],
      use_closures: true,
    });
  });

  it("builds a proposal input containing only user-selected points", () => {
    const input = buildProposalInput(
      ORIGIN,
      DESTINATION,
      STOPS,
      "Ring road",
    );
    expect(input).toEqual({
      origin: ORIGIN,
      destination: DESTINATION,
      via_points: STOPS,
      blocked_edge_ids: [],
      use_closures: true,
      note: "Ring road",
    });
    expect(input).not.toHaveProperty("result");
    expect(input).not.toHaveProperty("polyline6");
    expect(input).not.toHaveProperty("edge_ids");
  });
});

describe("routeErrorMessage", () => {
  it("maps typed routing and closure errors to clear messages", () => {
    const cases: [string, RegExp][] = [
      ["no_route", /^No route found between these points/],
      ["off_road", /too far from a road/],
      ["outside_bbox", /outside the map area/],
      ["route_timeout", /timed out/],
      ["unknown_edge", /blocked road is not on the current map/],
      ["invalid_coordinate", /coordinates are not valid/],
      ["closure_limit_reached", /closure limit/],
      ["closure_not_found", /no longer active/],
      ["graph_changed", /map data changed/],
      ["routing_unavailable", /route service is unavailable/],
      ["rate_limited", /Too many requests/],
      ["session_ended", /session has ended/],
      ["network_error", /Could not reach the server/],
    ];
    for (const [code, pattern] of cases) {
      const message = routeErrorMessage(new ApiError(422, code, "server text"));
      expect(message).toMatch(pattern);
    }
  });

  it("prefers the safe server validation message when available", () => {
    expect(
      routeErrorMessage(
        new ApiError(422, "validation_error", "Too many via points"),
      ),
    ).toBe("Too many via points");
    expect(
      routeErrorMessage(new ApiError(400, "validation_error", "Bad input")),
    ).toBe("Bad input");
  });

  it("falls back safely for unknown errors and non-API errors", () => {
    expect(
      routeErrorMessage(new ApiError(500, "unexpected_code", "Custom failure")),
    ).toBe("Custom failure");
    expect(
      routeErrorMessage(new ApiError(500, "unexpected_code", "   ")),
    ).toBe("Could not calculate a route preview. Try again.");
    expect(routeErrorMessage(new Error("boom"))).toBe(
      "Could not calculate a route preview. Try again.",
    );
    expect(routeErrorMessage("boom")).toBe(
      "Could not calculate a route preview. Try again.",
    );
  });
});

describe("LatestRequestGate", () => {
  it("marks only the most recent request as latest", () => {
    const gate = new LatestRequestGate();
    const first = gate.begin();
    expect(gate.isLatest(first)).toBe(true);
    const second = gate.begin();
    expect(gate.isLatest(first)).toBe(false);
    expect(gate.isLatest(second)).toBe(true);
  });

  it("invalidates in-flight requests without reusing tokens", () => {
    const gate = new LatestRequestGate();
    const first = gate.begin();
    gate.invalidate();
    expect(gate.isLatest(first)).toBe(false);
    const second = gate.begin();
    expect(second).toBeGreaterThan(first);
    expect(gate.isLatest(second)).toBe(true);
  });
});
