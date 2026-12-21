import { describe, expect, it } from "vitest";

import { makeSnapshot } from "@/test/helpers";

import { parseRealtimeMessage } from "./messages";

describe("parseRealtimeMessage", () => {
  it("parses a valid snapshot from a JSON string", () => {
    const snapshot = makeSnapshot({ version: 7 });
    const parsed = parseRealtimeMessage(JSON.stringify(snapshot));
    expect(parsed).toEqual({ type: "snapshot", snapshot });
  });

  it("rejects malformed snapshots", () => {
    expect(
      parseRealtimeMessage({
        type: "snapshot",
        session_id: "session-1",
        version: 1,
      }),
    ).toBeNull();
    expect(
      parseRealtimeMessage({
        ...makeSnapshot(),
        closures: [{ id: "missing-fields" }],
      }),
    ).toBeNull();
  });

  it("parses control messages and rejects invalid JSON", () => {
    expect(parseRealtimeMessage('{"type":"ping"}')).toEqual({ type: "ping" });
    expect(parseRealtimeMessage({ type: "pong" })).toEqual({ type: "pong" });
    expect(parseRealtimeMessage("{not json")).toBeNull();
    expect(parseRealtimeMessage(null)).toBeNull();
    expect(parseRealtimeMessage({ type: "something-else" })).toEqual({
      type: "other",
    });
  });

  it("parses error messages with safe defaults", () => {
    expect(parseRealtimeMessage({ type: "error", code: "", message: "" })).toEqual({
      type: "error",
      code: "unknown_error",
      message: "The server reported an error.",
    });
  });

  it("rejects invalid session events", () => {
    expect(
      parseRealtimeMessage({
        type: "settings.updated",
        session_id: "session-1",
        version: 2,
      }),
    ).toBeNull();
    expect(
      parseRealtimeMessage({
        type: "closure.created",
        session_id: "session-1",
        version: 2,
        closure: {},
      }),
    ).toBeNull();
  });
});
