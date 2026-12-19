"""Typed routing errors with stable machine-readable codes."""

from __future__ import annotations


class RoutingError(Exception):
    """Base class for all routing failures."""

    code = "routing_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


class SnapError(RoutingError):
    """The point cannot be snapped to the road graph."""

    code = "off_road"


class NoRouteError(RoutingError):
    """No path exists between the requested waypoints."""

    code = "no_route"


class UnknownEdgeError(RoutingError):
    """A supplied edge id does not exist in the loaded graph."""

    code = "unknown_edge"


class GraphFormatError(RoutingError):
    """The prebuilt graph file is missing, corrupt, or an unknown version."""

    code = "graph_format_error"


class RouteTimeoutError(RoutingError):
    """The route search exceeded its deadline or expansion budget."""

    code = "route_timeout"
