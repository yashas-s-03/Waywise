import type { Coordinate } from "@/lib/api/types";

export type MapTool = "origin" | "destination" | "stop" | "block";

export interface EditorState {
  tool: MapTool | null;
  origin: Coordinate | null;
  destination: Coordinate | null;
  stops: Coordinate[];
}

export const initialEditorState: EditorState = {
  tool: null,
  origin: null,
  destination: null,
  stops: [],
};

export type EditorAction =
  | { type: "select-tool"; tool: MapTool }
  | { type: "clear-tool" }
  | { type: "click-map"; coordinate: Coordinate; maxStops: number }
  | { type: "drag-origin"; coordinate: Coordinate }
  | { type: "drag-destination"; coordinate: Coordinate }
  | { type: "drag-stop"; index: number; coordinate: Coordinate }
  | { type: "set-origin"; coordinate: Coordinate | null }
  | { type: "set-destination"; coordinate: Coordinate | null }
  | { type: "remove-stop"; index: number }
  | { type: "reset" };

/**
 * Pure host map editor state machine.
 *
 * Selecting the active tool again turns it off. Setting origin/destination
 * places the point and returns to browse mode; placing stops keeps the stop
 * tool active until the server-provided maximum is reached.
 */
export function editorReducer(
  state: EditorState,
  action: EditorAction,
): EditorState {
  switch (action.type) {
    case "select-tool":
      return {
        ...state,
        tool: state.tool === action.tool ? null : action.tool,
      };
    case "clear-tool":
      return { ...state, tool: null };
    case "click-map": {
      switch (state.tool) {
        case "origin":
          return { ...state, origin: action.coordinate, tool: null };
        case "destination":
          return { ...state, destination: action.coordinate, tool: null };
        case "stop": {
          if (state.stops.length >= action.maxStops) return state;
          const stops = [...state.stops, action.coordinate];
          return {
            ...state,
            stops,
            tool: stops.length >= action.maxStops ? null : state.tool,
          };
        }
        default:
          return state;
      }
    }
    case "drag-origin":
      return state.origin
        ? { ...state, origin: action.coordinate }
        : state;
    case "drag-destination":
      return state.destination
        ? { ...state, destination: action.coordinate }
        : state;
    case "drag-stop":
      if (action.index < 0 || action.index >= state.stops.length) return state;
      return {
        ...state,
        stops: state.stops.map((stop, index) =>
          index === action.index ? action.coordinate : stop,
        ),
      };
    case "set-origin":
      return { ...state, origin: action.coordinate };
    case "set-destination":
      return { ...state, destination: action.coordinate };
    case "remove-stop":
      if (action.index < 0 || action.index >= state.stops.length) return state;
      return {
        ...state,
        stops: state.stops.filter((_, index) => index !== action.index),
      };
    case "reset":
      return initialEditorState;
  }
}

export function canAddStop(state: EditorState, maxStops: number): boolean {
  return Number.isFinite(maxStops) && maxStops > 0 && state.stops.length < maxStops;
}

export function hasCompleteRoutePoints(state: EditorState): boolean {
  return state.origin !== null && state.destination !== null;
}
