"""Host-only route preview and snap endpoints."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import (
    ErrorResponse,
    get_routing_service,
    routing_http_exception,
)
from app.core.config import settings
from app.core.deps import require_role
from app.core.rate_limit import route_preview_rate_limiter, snap_rate_limiter
from app.db import get_db
from app.db.models import Session
from app.route_control.service import RouteControlError, resolve_blocked_edges
from app.routing.errors import RoutingError

router = APIRouter()


class Coordinate(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    lon: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)


class RoutePreviewRequest(BaseModel):
    origin: Coordinate
    destination: Coordinate
    via_points: list[Coordinate] = Field(default_factory=list)
    blocked_edge_ids: list[str] = Field(default_factory=list)
    use_closures: bool = True

    @field_validator("via_points")
    @classmethod
    def _validate_via_count(cls, value: list[Coordinate]) -> list[Coordinate]:
        max_vias = settings.route_max_via_points
        if len(value) > max_vias:
            raise ValueError(f"At most {max_vias} via_points are allowed")
        return value

    @field_validator("blocked_edge_ids")
    @classmethod
    def _validate_blocked_count(cls, value: list[str]) -> list[str]:
        max_blocked = settings.route_max_blocked_edges
        if len(value) > max_blocked:
            raise ValueError(
                f"At most {max_blocked} blocked_edge_ids are allowed"
            )
        return value


class SnappedViaResponse(BaseModel):
    kind: Literal["origin", "via", "destination"]
    via_index: int | None
    edge_id: str
    node_id: int
    edge_distance_m: float
    node_distance_m: float


class RoutePreviewResponse(BaseModel):
    polyline: str
    edge_ids: list[str]
    distance_m: float
    duration_s: float
    snapped_via: list[SnappedViaResponse]


class SnapRequest(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    lon: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)


class SnapResponse(BaseModel):
    edge_id: str
    reverse_edge_ids: list[str]
    node_id: int
    edge_distance_m: float
    node_distance_m: float
    edge_polyline: str


ROUTE_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    409: {"model": ErrorResponse, "description": "No route exists"},
    422: {"model": ErrorResponse, "description": "Invalid or unroutable point"},
    504: {"model": ErrorResponse, "description": "Routing deadline exceeded"},
}
SNAP_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorResponse, "description": "Invalid or unroutable point"},
    504: {"model": ErrorResponse, "description": "Routing deadline exceeded"},
}


@router.post(
    "/sessions/{session_id}/route/preview",
    response_model=RoutePreviewResponse,
    responses=ROUTE_ERROR_RESPONSES,
)
async def preview_route(
    payload: RoutePreviewRequest,
    request: Request,
    session: Session = Depends(require_role("host")),
    db: AsyncSession = Depends(get_db),
) -> RoutePreviewResponse:
    if not route_preview_rate_limiter.is_allowed(
        f"route_preview:{session.host_id}"
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many route preview requests. Try again later.",
        )
    try:
        blocked_edge_ids = await resolve_blocked_edges(
            db,
            session_id=session.id,
            explicit_blocked_edge_ids=payload.blocked_edge_ids,
            use_closures=payload.use_closures,
        )
    except RouteControlError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    service = get_routing_service(request)
    try:
        outcome = await service.route_preview(
            origin=(payload.origin.lat, payload.origin.lon),
            destination=(payload.destination.lat, payload.destination.lon),
            via_points=[(p.lat, p.lon) for p in payload.via_points],
            blocked_edge_ids=blocked_edge_ids,
            deadline_s=settings.route_deadline_s,
        )
    except RoutingError as exc:
        raise routing_http_exception(exc) from exc
    return RoutePreviewResponse(
        polyline=outcome.polyline,
        edge_ids=list(outcome.edge_ids),
        distance_m=outcome.distance_m,
        duration_s=outcome.duration_s,
        snapped_via=[
            SnappedViaResponse(
                kind=point.kind,
                via_index=point.via_index,
                edge_id=point.edge_id,
                node_id=point.node_id,
                edge_distance_m=point.edge_distance_m,
                node_distance_m=point.node_distance_m,
            )
            for point in outcome.snapped_via
        ],
    )


@router.post(
    "/sessions/{session_id}/snap",
    response_model=SnapResponse,
    responses=SNAP_ERROR_RESPONSES,
)
async def snap_point(
    payload: SnapRequest,
    request: Request,
    session: Session = Depends(require_role("host")),
) -> SnapResponse:
    if not snap_rate_limiter.is_allowed(f"snap:{session.host_id}"):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many snap requests. Try again later.",
        )
    service = get_routing_service(request)
    try:
        outcome = await service.snap(
            lat=payload.lat,
            lon=payload.lon,
            deadline_s=settings.route_deadline_s,
        )
    except RoutingError as exc:
        raise routing_http_exception(exc) from exc
    return SnapResponse(
        edge_id=outcome.edge_id,
        reverse_edge_ids=list(outcome.reverse_edge_ids),
        node_id=outcome.node_id,
        edge_distance_m=outcome.edge_distance_m,
        node_distance_m=outcome.node_distance_m,
        edge_polyline=outcome.edge_polyline,
    )
