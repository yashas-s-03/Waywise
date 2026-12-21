import { describe, expect, it } from "vitest";

import {
  canAddStop,
  editorReducer,
  hasCompleteRoutePoints,
  initialEditorState,
  type EditorState,
} from "./tools";

const ORIGIN = { lat: 12.9, lon: 77.59 };
const DESTINATION = { lat: 12.902, lon: 77.592 };
const STOP_A = { lat: 12.901, lon: 77.591 };
const STOP_B = { lat: 12.9015, lon: 77.5915 };

describe("editorReducer", () => {
  it("selects and toggles a tool, and clears it", () => {
    let state = editorReducer(initialEditorState, {
      type: "select-tool",
      tool: "origin",
    });
    expect(state.tool).toBe("origin");

    state = editorReducer(state, { type: "select-tool", tool: "origin" });
    expect(state.tool).toBeNull();

    state = editorReducer(state, { type: "select-tool", tool: "block" });
    expect(state.tool).toBe("block");
    state = editorReducer(state, { type: "clear-tool" });
    expect(state.tool).toBeNull();
  });

  it("places origin and destination clicks and returns to browse mode", () => {
    let state = editorReducer(initialEditorState, {
      type: "select-tool",
      tool: "origin",
    });
    state = editorReducer(state, {
      type: "click-map",
      coordinate: ORIGIN,
      maxStops: 3,
    });
    expect(state.origin).toEqual(ORIGIN);
    expect(state.tool).toBeNull();

    state = editorReducer(state, {
      type: "select-tool",
      tool: "destination",
    });
    state = editorReducer(state, {
      type: "click-map",
      coordinate: DESTINATION,
      maxStops: 3,
    });
    expect(state.destination).toEqual(DESTINATION);
    expect(state.tool).toBeNull();
    expect(hasCompleteRoutePoints(state)).toBe(true);
    expect(hasCompleteRoutePoints(initialEditorState)).toBe(false);
  });

  it("adds stops up to the server-provided limit then clears the tool", () => {
    let state = editorReducer(initialEditorState, {
      type: "select-tool",
      tool: "stop",
    });
    expect(canAddStop(state, 2)).toBe(true);
    state = editorReducer(state, {
      type: "click-map",
      coordinate: STOP_A,
      maxStops: 2,
    });
    expect(state.stops).toEqual([STOP_A]);
    expect(state.tool).toBe("stop");
    expect(canAddStop(state, 2)).toBe(true);

    state = editorReducer(state, {
      type: "click-map",
      coordinate: STOP_B,
      maxStops: 2,
    });
    expect(state.stops).toEqual([STOP_A, STOP_B]);
    expect(state.tool).toBeNull();
    expect(canAddStop(state, 2)).toBe(false);

    // Further clicks in browse mode do nothing.
    expect(
      editorReducer(state, {
        type: "click-map",
        coordinate: ORIGIN,
        maxStops: 2,
      }),
    ).toBe(state);
  });

  it("ignores map clicks when no placing tool is active", () => {
    const state = editorReducer(initialEditorState, {
      type: "click-map",
      coordinate: ORIGIN,
      maxStops: 3,
    });
    expect(state).toBe(initialEditorState);
  });

  it("enforces a zero or invalid server limit", () => {
    const stopTool = editorReducer(initialEditorState, {
      type: "select-tool",
      tool: "stop",
    });
    expect(canAddStop(stopTool, 0)).toBe(false);
    expect(canAddStop(stopTool, Number.NaN)).toBe(false);
    expect(
      editorReducer(stopTool, {
        type: "click-map",
        coordinate: STOP_A,
        maxStops: 0,
      }),
    ).toBe(stopTool);
  });

  it("drags existing markers and ignores drags for missing targets", () => {
    let state: EditorState = editorReducer(initialEditorState, {
      type: "set-origin",
      coordinate: ORIGIN,
    });
    expect(
      editorReducer(state, {
        type: "drag-origin",
        coordinate: ORIGIN,
      }),
    ).not.toBe(state);
    const moved = editorReducer(state, {
      type: "drag-origin",
      coordinate: STOP_B,
    });
    expect(moved.origin).toEqual(STOP_B);

    expect(
      editorReducer(initialEditorState, {
        type: "drag-origin",
        coordinate: STOP_B,
      }),
    ).toBe(initialEditorState);
    expect(
      editorReducer(initialEditorState, {
        type: "drag-destination",
        coordinate: STOP_B,
      }),
    ).toBe(initialEditorState);

    state = editorReducer(state, {
      type: "set-destination",
      coordinate: DESTINATION,
    });
    expect(
      editorReducer(state, {
        type: "drag-destination",
        coordinate: STOP_A,
      }).destination,
    ).toEqual(STOP_A);

    state = {
      ...state,
      stops: [STOP_A, STOP_B],
    };
    const draggedStop = editorReducer(state, {
      type: "drag-stop",
      index: 1,
      coordinate: ORIGIN,
    });
    expect(draggedStop.stops).toEqual([STOP_A, ORIGIN]);
    expect(
      editorReducer(state, {
        type: "drag-stop",
        index: 5,
        coordinate: ORIGIN,
      }),
    ).toBe(state);
  });

  it("removes stops by index and handles decoys", () => {
    const state: EditorState = {
      ...initialEditorState,
      stops: [STOP_A, STOP_B],
    };
    expect(
      editorReducer(state, { type: "remove-stop", index: 0 }).stops,
    ).toEqual([STOP_B]);
    expect(
      editorReducer(state, { type: "remove-stop", index: 4 }),
    ).toBe(state);
  });

  it("sets points explicitly (coordinate disclosure) and resets", () => {
    let state = editorReducer(initialEditorState, {
      type: "set-origin",
      coordinate: ORIGIN,
    });
    state = editorReducer(state, {
      type: "set-destination",
      coordinate: DESTINATION,
    });
    expect(state.origin).toEqual(ORIGIN);
    expect(state.destination).toEqual(DESTINATION);

    state = editorReducer(state, { type: "set-origin", coordinate: null });
    expect(state.origin).toBeNull();
    expect(editorReducer(state, { type: "reset" })).toBe(initialEditorState);
  });
});
