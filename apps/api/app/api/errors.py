"""Shared API error models and routing-error HTTP mapping."""

from __future__ import annotations

from fastapi import HTTPException, Request, status
from pydantic import BaseModel

from app.routing.errors import (
    NoRouteError,
    RouteTimeoutError,
    RoutingError,
    SnapError,
    UnknownEdgeError,
)
from app.routing.execution import RoutingService


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    detail: ErrorDetail


def routing_http_exception(exc: RoutingError) -> HTTPException:
    if isinstance(exc, RouteTimeoutError):
        status_code = status.HTTP_504_GATEWAY_TIMEOUT
    elif isinstance(exc, NoRouteError):
        status_code = status.HTTP_409_CONFLICT
    elif isinstance(exc, (SnapError, UnknownEdgeError)):
        status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    else:
        status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    return HTTPException(
        status_code=status_code,
        detail={"code": exc.code, "message": str(exc)},
    )


def get_routing_service(request: Request) -> RoutingService:
    service = getattr(request.app.state, "routing_service", None)
    if not isinstance(service, RoutingService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "routing_unavailable",
                "message": "Routing service is not ready",
            },
        )
    return service
