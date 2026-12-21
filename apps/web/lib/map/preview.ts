import { ApiError } from "@/lib/api/errors";
import type {
  Coordinate,
  ProposalCreateInput,
  RoutePreviewRequest,
} from "@/lib/api/types";

export const ROUTE_PREVIEW_DEBOUNCE_MS = 400;

const ROUTE_ERROR_MESSAGES: Record<string, string> = {
  no_route:
    "No route found between these points with the current closures. Try another point or remove a closure.",
  off_road:
    "One of the route points is too far from a road. Move it closer to a road and try again.",
  outside_bbox:
    "A route point is outside the map area. Pick a point inside the map area.",
  route_timeout:
    "The route preview timed out. Try again or simplify the route.",
  unknown_edge:
    "A blocked road is not on the current map. Remove that closure and try again.",
  invalid_coordinate:
    "Those coordinates are not valid. Check the latitude and longitude values.",
  validation_error:
    "The route request is not valid. Check the points and limits, then try again.",
  closure_limit_reached:
    "This session has reached its active road closure limit. Remove a closure before adding another.",
  closure_not_found:
    "That road closure is no longer active. The map will refresh.",
  graph_changed: "The map data changed. Refresh the page and try again.",
  routing_unavailable:
    "The route service is unavailable right now. Try again shortly.",
  rate_limited: "Too many requests. Wait a moment and try again.",
  session_ended: "This session has ended.",
  network_error:
    "Could not reach the server. Check your connection and try again.",
};

export function routeErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "validation_error" || error.code === "bad_request") {
      return error.message.trim() || ROUTE_ERROR_MESSAGES.validation_error;
    }
    const mapped = ROUTE_ERROR_MESSAGES[error.code];
    if (mapped) return mapped;
    return (
      error.message.trim() || "Could not calculate a route preview. Try again."
    );
  }
  return "Could not calculate a route preview. Try again.";
}

/** Build the exact request shared by preview and proposal creation. */
export function buildRouteRequest(
  origin: Coordinate,
  destination: Coordinate,
  stops: Coordinate[],
  blockedEdgeIds: string[] = [],
): RoutePreviewRequest {
  return {
    origin,
    destination,
    via_points: stops,
    blocked_edge_ids: blockedEdgeIds,
    use_closures: true,
  };
}

export function buildProposalInput(
  origin: Coordinate,
  destination: Coordinate,
  stops: Coordinate[],
  note: string,
): ProposalCreateInput {
  return {
    origin,
    destination,
    via_points: stops,
    blocked_edge_ids: [],
    use_closures: true,
    note,
  };
}

/**
 * Monotonic latest-wins guard for async route previews. Each new request
 * invalidates older in-flight responses even if an abort is not honoured.
 */
export class LatestRequestGate {
  private sequence = 0;

  begin(): number {
    this.sequence += 1;
    return this.sequence;
  }

  isLatest(token: number): boolean {
    return token === this.sequence;
  }

  invalidate(): void {
    this.sequence += 1;
  }
}
