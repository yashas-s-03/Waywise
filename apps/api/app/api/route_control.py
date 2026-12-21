"""Phase 3a endpoints: road closures, route proposals, and guest auto-accept."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import (
    ErrorResponse,
    get_routing_service,
    routing_http_exception,
)
from app.api.websocket import publish_events
from app.core.deps import require_route_control_role
from app.core.rate_limit import (
    closure_rate_limiter,
    proposal_action_rate_limiter,
    proposal_rate_limiter,
)
from app.db import get_db
from app.db.models import Session
from app.route_control import service
from app.route_control.schemas import (
    AutoAcceptSettingsRequest,
    ClosureCreateRequest,
    ClosureListResponse,
    ClosureResponse,
    ProposalCreateRequest,
    ProposalCurrentResponse,
    ProposalListResponse,
    ProposalResponse,
    SessionSettingsResponse,
)
from app.route_control.service import RouteControlError
from app.routing.errors import RoutingError

router = APIRouter()

ROUTE_CONTROL_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"model": ErrorResponse, "description": "Wrong role or not a session member"},
    404: {"model": ErrorResponse, "description": "Unknown session, closure, or proposal"},
    409: {
        "model": ErrorResponse,
        "description": "Invalid transition, graph changed, or session ended",
    },
    422: {"model": ErrorResponse, "description": "Validation or routing error"},
    429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    504: {"model": ErrorResponse, "description": "Routing deadline exceeded"},
}


def _http_exception(exc: RouteControlError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": str(exc)},
    )


async def _raise_service_error(exc: RouteControlError) -> None:
    if exc.events:
        await publish_events(exc.events)
    raise _http_exception(exc) from exc


def _graph_sha(request: Request) -> str:
    sha = getattr(request.app.state, "graph_sha", None)
    if not isinstance(sha, str) or not sha:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "routing_unavailable",
                "message": "Graph provenance is not ready",
            },
        )
    return sha


def _parse_uuid(raw: str, code: str, message: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": code, "message": message},
        )


def _check_rate(limiter: Any, key: str, message: str) -> None:
    if not limiter.is_allowed(key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=message,
        )


def _guest_id(session: Session) -> uuid.UUID:
    if session.guest_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "forbidden", "message": "Guest access required"},
        )
    return session.guest_id


@router.post(
    "/sessions/{session_id}/closures",
    response_model=ClosureResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def create_closure_endpoint(
    payload: ClosureCreateRequest,
    request: Request,
    session: Session = Depends(require_route_control_role("host")),
    db: AsyncSession = Depends(get_db),
) -> ClosureResponse:
    session_id = session.id
    actor_id = session.host_id
    _check_rate(
        closure_rate_limiter,
        f"closure:{session_id}",
        "Too many closure requests. Try again later.",
    )
    routing = get_routing_service(request)
    try:
        result, events = await service.create_closure(
            db,
            routing=routing,
            graph_sha=_graph_sha(request),
            session_id=session_id,
            actor_id=actor_id,
            payload=payload,
        )
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    except RoutingError as exc:
        raise routing_http_exception(exc) from exc
    await publish_events(events)
    return result


@router.delete(
    "/sessions/{session_id}/closures/{closure_id}",
    response_model=ClosureResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def delete_closure_endpoint(
    request: Request,
    closure_id: str = Path(...),
    session: Session = Depends(require_route_control_role("host")),
    db: AsyncSession = Depends(get_db),
) -> ClosureResponse:
    session_id = session.id
    actor_id = session.host_id
    cid = _parse_uuid(closure_id, "closure_not_found", "Closure not found")
    _check_rate(
        closure_rate_limiter,
        f"closure:{session_id}",
        "Too many closure requests. Try again later.",
    )
    routing = get_routing_service(request)
    try:
        result, events = await service.remove_closure(
            db,
            routing=routing,
            session_id=session_id,
            closure_id=cid,
            actor_id=actor_id,
        )
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    except RoutingError as exc:
        raise routing_http_exception(exc) from exc
    await publish_events(events)
    return result


@router.get(
    "/sessions/{session_id}/closures",
    response_model=ClosureListResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def list_closures_endpoint(
    request: Request,
    session: Session = Depends(require_route_control_role("member")),
    db: AsyncSession = Depends(get_db),
) -> ClosureListResponse:
    session_id = session.id
    routing = get_routing_service(request)
    try:
        return await service.list_closures(
            db, routing=routing, session_id=session_id
        )
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    except RoutingError as exc:
        raise routing_http_exception(exc) from exc


@router.post(
    "/sessions/{session_id}/proposals",
    response_model=ProposalResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def create_proposal_endpoint(
    payload: ProposalCreateRequest,
    request: Request,
    session: Session = Depends(require_route_control_role("host")),
    db: AsyncSession = Depends(get_db),
) -> ProposalResponse:
    session_id = session.id
    host_id = session.host_id
    _check_rate(
        proposal_rate_limiter,
        f"proposal:{session_id}",
        "Too many proposal requests. Try again later.",
    )
    routing = get_routing_service(request)
    try:
        result, events = await service.create_proposal(
            db,
            routing=routing,
            graph_sha=_graph_sha(request),
            session_id=session_id,
            host_id=host_id,
            payload=payload,
        )
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    except RoutingError as exc:
        raise routing_http_exception(exc) from exc
    await publish_events(events)
    return result


@router.get(
    "/sessions/{session_id}/proposals",
    response_model=ProposalListResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def list_proposals_endpoint(
    session: Session = Depends(require_route_control_role("member")),
    db: AsyncSession = Depends(get_db),
) -> ProposalListResponse:
    session_id = session.id
    try:
        result, events = await service.list_proposals(db, session_id)
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    await publish_events(events)
    return result


@router.get(
    "/sessions/{session_id}/proposals/current",
    response_model=ProposalCurrentResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def current_proposals_endpoint(
    session: Session = Depends(require_route_control_role("member")),
    db: AsyncSession = Depends(get_db),
) -> ProposalCurrentResponse:
    session_id = session.id
    try:
        result, events = await service.current_proposals(db, session_id)
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    await publish_events(events)
    return result


@router.post(
    "/sessions/{session_id}/proposals/{proposal_id}/accept",
    response_model=ProposalResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def accept_proposal_endpoint(
    request: Request,
    proposal_id: str = Path(...),
    session: Session = Depends(require_route_control_role("guest")),
    db: AsyncSession = Depends(get_db),
) -> ProposalResponse:
    session_id = session.id
    actor_id = _guest_id(session)
    pid = _parse_uuid(proposal_id, "proposal_not_found", "Proposal not found")
    _check_rate(
        proposal_action_rate_limiter,
        f"proposal_action:{session_id}:{actor_id}",
        "Too many proposal actions. Try again later.",
    )
    try:
        result, events = await service.decide_proposal(
            db,
            session_id=session_id,
            proposal_id=pid,
            actor_id=actor_id,
            decision="accepted",
            graph_sha=_graph_sha(request),
        )
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    await publish_events(events)
    return result


@router.post(
    "/sessions/{session_id}/proposals/{proposal_id}/decline",
    response_model=ProposalResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def decline_proposal_endpoint(
    request: Request,
    proposal_id: str = Path(...),
    session: Session = Depends(require_route_control_role("guest")),
    db: AsyncSession = Depends(get_db),
) -> ProposalResponse:
    session_id = session.id
    actor_id = _guest_id(session)
    pid = _parse_uuid(proposal_id, "proposal_not_found", "Proposal not found")
    _check_rate(
        proposal_action_rate_limiter,
        f"proposal_action:{session_id}:{actor_id}",
        "Too many proposal actions. Try again later.",
    )
    try:
        result, events = await service.decide_proposal(
            db,
            session_id=session_id,
            proposal_id=pid,
            actor_id=actor_id,
            decision="declined",
            graph_sha=_graph_sha(request),
        )
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    await publish_events(events)
    return result


@router.post(
    "/sessions/{session_id}/proposals/{proposal_id}/withdraw",
    response_model=ProposalResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def withdraw_proposal_endpoint(
    proposal_id: str = Path(...),
    session: Session = Depends(require_route_control_role("host")),
    db: AsyncSession = Depends(get_db),
) -> ProposalResponse:
    session_id = session.id
    actor_id = session.host_id
    pid = _parse_uuid(proposal_id, "proposal_not_found", "Proposal not found")
    _check_rate(
        proposal_action_rate_limiter,
        f"proposal_action:{session_id}:{actor_id}",
        "Too many proposal actions. Try again later.",
    )
    try:
        result, events = await service.withdraw_proposal(
            db,
            session_id=session_id,
            proposal_id=pid,
            actor_id=actor_id,
        )
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    await publish_events(events)
    return result


@router.put(
    "/sessions/{session_id}/settings/auto-accept",
    response_model=SessionSettingsResponse,
    responses=ROUTE_CONTROL_ERROR_RESPONSES,
)
async def update_auto_accept_endpoint(
    payload: AutoAcceptSettingsRequest,
    session: Session = Depends(require_route_control_role("guest")),
    db: AsyncSession = Depends(get_db),
) -> SessionSettingsResponse:
    session_id = session.id
    guest_id = _guest_id(session)
    _check_rate(
        proposal_action_rate_limiter,
        f"proposal_action:{session_id}:{guest_id}",
        "Too many proposal actions. Try again later.",
    )
    try:
        result, events = await service.update_auto_accept(
            db,
            session_id=session_id,
            guest_id=guest_id,
            enabled=payload.auto_accept_host_proposals,
        )
    except RouteControlError as exc:
        await _raise_service_error(exc)
        raise AssertionError("unreachable")  # pragma: no cover
    await publish_events(events)
    return result
