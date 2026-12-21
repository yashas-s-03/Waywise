import { describe, expect, it } from "vitest";

import {
  ApiError,
  BACKEND_ERROR_CODES,
  apiErrorFromBody,
  apiErrorFromResponse,
  invalidResponseError,
  networkError,
} from "./errors";

describe("backend error mapping", () => {
  it.each(BACKEND_ERROR_CODES)(
    "preserves backend error code and message for %s",
    async (code) => {
      const message = `backend message for ${code}`;
      const response = new Response(
        JSON.stringify({ detail: { code, message } }),
        { status: 422, headers: { "content-type": "application/json" } },
      );

      const error = await apiErrorFromResponse(response);

      expect(error).toBeInstanceOf(ApiError);
      expect(error).toBeInstanceOf(Error);
      expect(error.name).toBe("ApiError");
      expect(error.status).toBe(422);
      expect(error.code).toBe(code);
      expect(error.message).toBe(message);
    },
  );

  it("covers every backend code known to the API contracts", () => {
    expect(new Set(BACKEND_ERROR_CODES).size).toBe(BACKEND_ERROR_CODES.length);
    expect(BACKEND_ERROR_CODES).toEqual(
      expect.arrayContaining([
        "missing_token",
        "invalid_signature",
        "invalid_token",
        "missing_auth_time",
        "token_expired",
        "auth_max_exceeded",
        "unknown_user",
        "forbidden",
        "session_not_found",
        "session_ended",
        "proposal_not_found",
        "closure_not_found",
        "closure_limit_reached",
        "invalid_transition",
        "validation_error",
        "graph_changed",
        "routing_unavailable",
        "graph_metadata_missing",
        "invalid_coordinate",
        "outside_bbox",
        "off_road",
        "no_route",
        "unknown_edge",
        "route_timeout",
        "graph_format_error",
        "routing_error",
        "auth_timeout",
        "message_too_large",
        "invalid_json",
        "not_authenticated",
        "already_authenticated",
        "unknown_message_type",
      ]),
    );
  });
});

describe("unknown and legacy error shapes", () => {
  it("maps a plain-string legacy detail with a status-derived code", () => {
    const error = apiErrorFromBody(404, { detail: "Invite not found" });
    expect(error.status).toBe(404);
    expect(error.code).toBe("not_found");
    expect(error.message).toBe("Invite not found");
  });

  it("bounds legacy string messages and never echoes unknown fields", () => {
    const longMessage = "x".repeat(500);
    const error = apiErrorFromBody(400, {
      detail: longMessage,
      secret: "should-not-appear",
    });
    expect(error.code).toBe("bad_request");
    expect(error.message).toHaveLength(300);
    expect(error.message).not.toContain("should-not-appear");
  });

  it("maps validation detail arrays to a safe generic validation error", () => {
    const error = apiErrorFromBody(422, {
      detail: [{ loc: ["body", "origin"], msg: "arbitrary internals" }],
    });
    expect(error.code).toBe("validation_error");
    expect(error.status).toBe(422);
    expect(error.message).toBe(
      "Please check the submitted values and try again.",
    );
    expect(error.message).not.toContain("arbitrary internals");
  });

  it.each([
    [400, "bad_request", "The request could not be completed."],
    [401, "unauthorized", "Authentication is required."],
    [403, "forbidden", "You do not have permission to do that."],
    [404, "not_found", "The requested resource was not found."],
    [409, "conflict", "The request conflicts with the current state."],
    [422, "validation_error", "Please check the submitted values and try again."],
    [429, "rate_limited", "Too many requests. Please try again later."],
    [503, "service_unavailable", "The service is temporarily unavailable."],
    [500, "http_error", "Something went wrong. Please try again."],
  ])(
    "uses a safe generic error for unknown shapes at status %i",
    (status, code, message) => {
      for (const body of [
        null,
        {},
        { detail: null },
        { detail: { code: 123, message: "bad" } },
        { detail: { code: "x" } },
        { detail: { message: "only message" } },
        { detail: { code: "x", message: "   " } },
      ]) {
        const error = apiErrorFromBody(status, body);
        expect(error.status).toBe(status);
        expect(error.code).toBe(code);
        expect(error.message).toBe(message);
      }
    },
  );

  it("handles a non-JSON error body safely", async () => {
    const response = new Response("<html>gateway error</html>", {
      status: 500,
      headers: { "content-type": "text/html" },
    });
    const error = await apiErrorFromResponse(response);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(500);
    expect(error.code).toBe("http_error");
    expect(error.message).toBe("Something went wrong. Please try again.");
  });

  it("constructs network and invalid-response errors", () => {
    expect(networkError()).toMatchObject({
      status: 0,
      code: "network_error",
    });
    expect(invalidResponseError(200)).toMatchObject({
      status: 200,
      code: "invalid_response",
    });
  });
});
