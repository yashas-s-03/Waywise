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
    for (const edge_polylines of [undefined, "not-an-array", [1]]) {
      expect(
        parseRealtimeMessage({
          type: "closure.created",
          session_id: "session-1",
          version: 2,
          closure: {
            id: "closure-1",
            session_id: "session-1",
            edge_ids: ["e1"],
            edge_polylines,
            label: "Bridge out",
            created_by: "host-1",
            created_at: "2026-12-21T10:00:00Z",
            expires_at: null,
            removed_at: null,
            graph_sha: "graph-sha",
          },
        }),
      ).toBeNull();
    }
  });

  it("accepts closure geometry in realtime snapshots and events", () => {
    const closure = {
      id: "closure-1",
      session_id: "session-1",
      edge_ids: ["e1"],
      edge_polylines: ["_ijrW_~u~rCclA~ts~fH"],
      label: "Bridge out",
      created_by: "host-1",
      created_at: "2026-12-21T10:00:00Z",
      expires_at: null,
      removed_at: null,
      graph_sha: "graph-sha",
    };
    const event = {
      type: "closure.created" as const,
      session_id: "session-1",
      version: 2,
      closure,
    };
    expect(parseRealtimeMessage(event)).toEqual({
      type: "event",
      event,
    });
    const snapshot = makeSnapshot({ closures: [closure] });
    expect(parseRealtimeMessage(snapshot)).toEqual({
      type: "snapshot",
      snapshot,
    });
  });
});
