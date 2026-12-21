"""Route control state machine: closures, proposals, settings, and expiry.

Every proposal status change is an atomic conditional SQL ``UPDATE ... WHERE
status = 'pending' ... RETURNING`` (never a read-then-write) inside one
transaction. Events are built only after all transitions succeed and are
returned to the caller to publish strictly after ``commit``.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db import crud
from app.db.models import Closure, Proposal
from app.db.models import Session as SessionModel
from app.route_control.schemas import (
    ClosureCreateRequest,
    ClosureListResponse,
    ClosureRemovedMessage,
    ClosureResponse,
    ClosureCreatedMessage,
    Coordinate,
    ProposalCreateRequest,
    ProposalCreatedMessage,
    ProposalCurrentResponse,
    ProposalListResponse,
    ProposalResponse,
    ProposalResult,
    ProposalUpdatedMessage,
    ServerEventMessage,
    SessionSettingsResponse,
    SettingsUpdatedMessage,
    SnappedViaResult,
    SnapshotMessage,
)
from app.routing.execution import RoutingService


class RouteControlError(Exception):
    """Typed service error; optional events were committed before the error."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        events: list[ServerEventMessage] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.events: list[ServerEventMessage] = list(events or [])


def _now() -> datetime:
    return datetime.now(UTC)


def closure_to_schema(
    closure: Closure, edge_polylines: Sequence[str]
) -> ClosureResponse:
    return ClosureResponse(
        id=str(closure.id),
        session_id=str(closure.session_id),
        edge_ids=list(closure.edge_ids),
        edge_polylines=list(edge_polylines),
        label=closure.label,
        created_by=str(closure.created_by),
        created_at=closure.created_at,
        expires_at=closure.expires_at,
        removed_at=closure.removed_at,
        graph_sha=closure.graph_sha,
    )


def _aligned_edge_polylines(
    edge_ids: Sequence[str], polylines: dict[str, str]
) -> list[str]:
    """Return polylines aligned with ``edge_ids``, or ``[]`` if one is missing."""
    aligned: list[str] = []
    for edge_id in edge_ids:
        polyline = polylines.get(edge_id)
        if polyline is None:
            return []
        aligned.append(polyline)
    return aligned


async def _closure_schemas(
    routing: RoutingService, closures: Sequence[Closure]
) -> list[ClosureResponse]:
    """Build closure responses with one batched geometry lookup for all rows."""
    unique_edge_ids: list[str] = []
    seen: set[str] = set()
    for closure in closures:
        for edge_id in closure.edge_ids:
            if edge_id not in seen:
                seen.add(edge_id)
                unique_edge_ids.append(edge_id)
    polylines: dict[str, str] = {}
    if unique_edge_ids:
        polylines = await routing.edge_polylines(
            unique_edge_ids, deadline_s=settings.route_deadline_s
        )
    return [
        closure_to_schema(
            closure,
            _aligned_edge_polylines(closure.edge_ids, polylines),
        )
        for closure in closures
    ]


async def resolve_blocked_edges(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    explicit_blocked_edge_ids: Sequence[str],
    use_closures: bool,
) -> list[str]:
    """Merge explicit blocks with active closure edges, dedupe, and enforce cap.

    Shared by route preview and proposal creation so both compute the exact
    same effective blocked edge list and validation error.
    """
    closure_edge_groups: list[list[str]] = []
    if use_closures:
        now_pre = _now()
        closure_result = await db.execute(
            select(Closure.edge_ids)
            .where(
                Closure.session_id == session_id,
                Closure.removed_at.is_(None),
                or_(Closure.expires_at.is_(None), Closure.expires_at > now_pre),
            )
            .order_by(Closure.created_at, Closure.id)
        )
        closure_edge_groups = list(closure_result.scalars().all())
    # Release any dependency read transaction before awaiting routing work.
    await db.rollback()

    blocked: list[str] = []
    seen: set[str] = set()
    sources: list[str] = list(explicit_blocked_edge_ids)
    for group in closure_edge_groups:
        sources.extend(group)
    for edge_id in sources:
        if edge_id not in seen:
            seen.add(edge_id)
            blocked.append(edge_id)
    max_blocked = settings.route_max_blocked_edges
    if len(blocked) > max_blocked:
        raise RouteControlError(
            422,
            "validation_error",
            f"At most {max_blocked} blocked edges are allowed",
        )
    return blocked


def proposal_to_schema(proposal: Proposal) -> ProposalResponse:
    return ProposalResponse(
        id=str(proposal.id),
        session_id=str(proposal.session_id),
        seq=proposal.seq,
        created_by=str(proposal.created_by),
        origin=Coordinate.model_validate(proposal.origin),
        destination=Coordinate.model_validate(proposal.destination),
        via_points=[Coordinate.model_validate(point) for point in proposal.via_points],
        blocked_edge_ids=list(proposal.blocked_edge_ids),
        result=ProposalResult.model_validate(proposal.result),
        note=proposal.note,
        status=proposal.status,  # type: ignore[arg-type]
        auto_accepted=proposal.auto_accepted,
        created_at=proposal.created_at,
        expires_at=proposal.expires_at,
        decided_at=proposal.decided_at,
        decided_by=str(proposal.decided_by) if proposal.decided_by else None,
        graph_sha=proposal.graph_sha,
    )


async def _bump_session_version(
    db: AsyncSession,
    session_id: uuid.UUID,
    now: datetime,
    *,
    extra_values: dict[str, Any] | None = None,
) -> int | None:
    values: dict[str, Any] = {
        "version": SessionModel.version + 1,
        "updated_at": now,
    }
    if extra_values:
        values.update(extra_values)
    stmt = (
        update(SessionModel)
        .where(SessionModel.id == session_id, SessionModel.status == "active")
        .values(**values)
        .returning(SessionModel.version)
        .execution_options(synchronize_session=False)
    )
    result = await db.execute(stmt)
    version: int | None = result.scalar_one_or_none()
    return version


async def _lock_active_session(
    db: AsyncSession, session_id: uuid.UUID
) -> SessionModel:
    """Take the per-session write lock before touching closures/proposals.

    Every mutation and expiry path locks the session row first, then child
    rows, so concurrent create/accept/decline/withdraw/expire cannot deadlock.
    """
    result = await db.execute(
        select(SessionModel)
        .where(SessionModel.id == session_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    session = result.scalar_one_or_none()
    if session is None:
        raise RouteControlError(404, "session_not_found", "Session not found")
    if session.status != "active":
        raise RouteControlError(409, "session_ended", "Session is no longer active")
    return session


async def _expire_pending(
    db: AsyncSession, session_id: uuid.UUID, now: datetime
) -> list[Proposal]:
    stmt = (
        update(Proposal)
        .where(
            Proposal.session_id == session_id,
            Proposal.status == "pending",
            Proposal.expires_at <= now,
        )
        .values(status="expired", decided_at=now)
        .returning(Proposal)
        .execution_options(synchronize_session=False)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def _expire_single_pending(
    db: AsyncSession, proposal_id: uuid.UUID, session_id: uuid.UUID, now: datetime
) -> Proposal | None:
    stmt = (
        update(Proposal)
        .where(
            Proposal.id == proposal_id,
            Proposal.session_id == session_id,
            Proposal.status == "pending",
            Proposal.expires_at <= now,
        )
        .values(status="expired", decided_at=now)
        .returning(Proposal)
        .execution_options(synchronize_session=False)
    )
    result = await db.execute(stmt)
    proposal: Proposal | None = result.scalar_one_or_none()
    return proposal


async def _resolve_expired_pending(
    db: AsyncSession, session_id: uuid.UUID
) -> tuple[list[Proposal], int | None]:
    await _lock_active_session(db, session_id)
    now = _now()
    expired = await _expire_pending(db, session_id, now)
    if not expired:
        return [], None
    version = await _bump_session_version(db, session_id, now)
    if version is None:
        raise RouteControlError(
            409, "session_ended", "Session is no longer active"
        )
    await crud.audit(
        db,
        None,
        "proposal.expire",
        {
            "session_id": str(session_id),
            "proposal_ids": [str(proposal.id) for proposal in expired],
        },
    )
    await db.commit()
    return expired, version


def _expired_events(
    session_id: uuid.UUID, version: int, expired: list[Proposal]
) -> list[ServerEventMessage]:
    return [
        ProposalUpdatedMessage(
            session_id=str(session_id),
            version=version,
            proposal=proposal_to_schema(proposal),
        )
        for proposal in expired
    ]


def _expire_error(
    session_id: uuid.UUID, version: int, proposal: Proposal
) -> RouteControlError:
    event = ProposalUpdatedMessage(
        session_id=str(session_id),
        version=version,
        proposal=proposal_to_schema(proposal),
    )
    return RouteControlError(
        409,
        "invalid_transition",
        "Proposal has expired",
        events=[event],
    )


async def _classify_failed_transition(
    db: AsyncSession,
    *,
    proposal_id: uuid.UUID,
    session_id: uuid.UUID,
    now: datetime,
) -> Proposal:
    """Resolve an expired pending proposal or return the current row.

    Expiry is itself a real transition, so it is committed (with events on the
    raised error) before the invalid requested transition is reported.
    """
    expired = await _expire_single_pending(db, proposal_id, session_id, now)
    if expired is not None:
        try:
            version = await _bump_session_version(db, session_id, now)
            if version is None:
                raise RouteControlError(
                    409, "session_ended", "Session is no longer active"
                )
            await crud.audit(
                db,
                None,
                "proposal.expire",
                {"session_id": str(session_id), "proposal_ids": [str(proposal_id)]},
            )
            error = _expire_error(session_id, version, expired)
            await db.commit()
        except Exception:
            await db.rollback()
            raise
        raise error

    result = await db.execute(
        select(Proposal)
        .where(Proposal.id == proposal_id, Proposal.session_id == session_id)
        .execution_options(populate_existing=True)
    )
    existing: Proposal | None = result.scalar_one_or_none()
    if existing is None:
        await db.rollback()
        raise RouteControlError(404, "proposal_not_found", "Proposal not found")
    return existing


async def create_closure(
    db: AsyncSession,
    *,
    routing: RoutingService,
    graph_sha: str,
    session_id: uuid.UUID,
    actor_id: uuid.UUID,
    payload: ClosureCreateRequest,
) -> tuple[ClosureResponse, list[ServerEventMessage]]:
    # Release the dependency read transaction before awaiting graph work.
    await db.rollback()
    expanded_ids = await routing.expand_edges(
        [payload.edge_id], deadline_s=settings.route_deadline_s
    )
    polylines = await routing.edge_polylines(
        expanded_ids, deadline_s=settings.route_deadline_s
    )
    try:
        await _lock_active_session(db, session_id)

        now = _now()
        expires_at = (
            payload.expires_at.astimezone(UTC)
            if payload.expires_at is not None
            else None
        )
        if expires_at is not None and expires_at <= now:
            raise RouteControlError(
                422, "validation_error", "expires_at must be in the future"
            )
        active_count = await db.scalar(
            select(func.count())
            .select_from(Closure)
            .where(
                Closure.session_id == session_id,
                Closure.removed_at.is_(None),
                or_(Closure.expires_at.is_(None), Closure.expires_at > now),
            )
        )
        if int(active_count or 0) >= settings.closure_max_active:
            raise RouteControlError(
                409,
                "closure_limit_reached",
                f"At most {settings.closure_max_active} active closures are allowed",
            )

        closure = Closure(
            id=uuid.uuid4(),
            session_id=session_id,
            edge_ids=list(expanded_ids),
            label=payload.label,
            created_by=actor_id,
            created_at=now,
            expires_at=expires_at,
            removed_at=None,
            graph_sha=graph_sha,
        )
        db.add(closure)
        await db.flush()
        version = await _bump_session_version(db, session_id, now)
        if version is None:
            raise RouteControlError(
                409, "session_ended", "Session is no longer active"
            )
        await crud.audit(
            db,
            actor_id,
            "closure.create",
            {"session_id": str(session_id), "closure_id": str(closure.id)},
        )
        schema = closure_to_schema(
            closure, _aligned_edge_polylines(closure.edge_ids, polylines)
        )
        event = ClosureCreatedMessage(
            session_id=str(session_id), version=version, closure=schema
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return schema, [event]


async def list_closures(
    db: AsyncSession,
    *,
    routing: RoutingService,
    session_id: uuid.UUID,
) -> ClosureListResponse:
    now = _now()
    result = await db.execute(
        select(Closure)
        .where(
            Closure.session_id == session_id,
            Closure.removed_at.is_(None),
            or_(Closure.expires_at.is_(None), Closure.expires_at > now),
        )
        .order_by(Closure.created_at, Closure.id)
    )
    rows = list(result.scalars().all())
    closures = await _closure_schemas(routing, rows)
    return ClosureListResponse(closures=closures)


async def remove_closure(
    db: AsyncSession,
    *,
    routing: RoutingService,
    session_id: uuid.UUID,
    closure_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> tuple[ClosureResponse, list[ServerEventMessage]]:
    edge_ids = await db.scalar(
        select(Closure.edge_ids).where(
            Closure.id == closure_id,
            Closure.session_id == session_id,
        )
    )
    # Release the read transaction before awaiting routing geometry work.
    await db.rollback()
    polylines: dict[str, str] = {}
    if edge_ids:
        polylines = await routing.edge_polylines(
            list(edge_ids), deadline_s=settings.route_deadline_s
        )
    try:
        await _lock_active_session(db, session_id)
        now = _now()
        stmt = (
            update(Closure)
            .where(
                Closure.id == closure_id,
                Closure.session_id == session_id,
                Closure.removed_at.is_(None),
                or_(Closure.expires_at.is_(None), Closure.expires_at > now),
            )
            .values(removed_at=now)
            .returning(Closure)
            .execution_options(synchronize_session=False)
        )
        result = await db.execute(stmt)
        closure: Closure | None = result.scalar_one_or_none()
        if closure is None:
            existing = await db.scalar(
                select(Closure.id).where(
                    Closure.id == closure_id,
                    Closure.session_id == session_id,
                )
            )
            if existing is None:
                raise RouteControlError(
                    404, "closure_not_found", "Closure not found"
                )
            raise RouteControlError(
                409, "invalid_transition", "Closure is no longer active"
            )
        version = await _bump_session_version(db, session_id, now)
        if version is None:
            raise RouteControlError(
                409, "session_ended", "Session is no longer active"
            )
        await crud.audit(
            db,
            actor_id,
            "closure.remove",
            {"session_id": str(session_id), "closure_id": str(closure.id)},
        )
        schema = closure_to_schema(
            closure, _aligned_edge_polylines(closure.edge_ids, polylines)
        )
        event = ClosureRemovedMessage(
            session_id=str(session_id), version=version, closure=schema
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return schema, [event]


async def create_proposal(
    db: AsyncSession,
    *,
    routing: RoutingService,
    graph_sha: str,
    session_id: uuid.UUID,
    host_id: uuid.UUID,
    payload: ProposalCreateRequest,
) -> tuple[ProposalResponse, list[ServerEventMessage]]:
    blocked = await resolve_blocked_edges(
        db,
        session_id=session_id,
        explicit_blocked_edge_ids=payload.blocked_edge_ids,
        use_closures=payload.use_closures,
    )

    outcome = await routing.route_preview(
        origin=(payload.origin.lat, payload.origin.lon),
        destination=(payload.destination.lat, payload.destination.lon),
        via_points=[(point.lat, point.lon) for point in payload.via_points],
        blocked_edge_ids=blocked,
        deadline_s=settings.route_deadline_s,
    )
    result_snapshot = ProposalResult(
        polyline6=outcome.polyline,
        edge_ids=list(outcome.edge_ids),
        distance_m=outcome.distance_m,
        duration_s=outcome.duration_s,
        snapped_via=[
            SnappedViaResult(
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

    try:
        session = await _lock_active_session(db, session_id)

        now = _now()
        expired = await _expire_pending(db, session_id, now)
        superseded_stmt = (
            update(Proposal)
            .where(
                Proposal.session_id == session_id,
                Proposal.status == "pending",
            )
            .values(status="superseded", decided_at=now)
            .returning(Proposal)
            .execution_options(synchronize_session=False)
        )
        superseded_result = await db.execute(superseded_stmt)
        superseded = list(superseded_result.scalars().all())

        next_seq = session.proposal_seq + 1
        auto_accept = bool(session.auto_accept_host_proposals) and (
            session.guest_id is not None
        )
        status = "accepted" if auto_accept else "pending"
        proposal = Proposal(
            id=uuid.uuid4(),
            session_id=session_id,
            seq=next_seq,
            created_by=host_id,
            origin=payload.origin.model_dump(),
            destination=payload.destination.model_dump(),
            via_points=[point.model_dump() for point in payload.via_points],
            blocked_edge_ids=blocked,
            result=result_snapshot.model_dump(),
            note=payload.note,
            status=status,
            auto_accepted=auto_accept,
            created_at=now,
            expires_at=now + timedelta(seconds=settings.proposal_ttl_s),
            decided_at=now if auto_accept else None,
            decided_by=session.guest_id if auto_accept else None,
            graph_sha=graph_sha,
        )
        db.add(proposal)
        await db.flush()

        session_values: dict[str, Any] = {
            "proposal_seq": next_seq,
            "version": SessionModel.version + 1,
            "updated_at": now,
        }
        if auto_accept:
            session_values["active_proposal_id"] = proposal.id
        version = (
            await db.execute(
                update(SessionModel)
                .where(
                    SessionModel.id == session_id,
                    SessionModel.status == "active",
                )
                .values(**session_values)
                .returning(SessionModel.version)
                .execution_options(synchronize_session=False)
            )
        ).scalar_one_or_none()
        if version is None:
            raise RouteControlError(
                409, "session_ended", "Session is no longer active"
            )

        for previous in expired:
            await crud.audit(
                db,
                None,
                "proposal.expire",
                {
                    "session_id": str(session_id),
                    "proposal_ids": [str(previous.id)],
                },
            )
        for previous in superseded:
            await crud.audit(
                db,
                host_id,
                "proposal.supersede",
                {
                    "session_id": str(session_id),
                    "proposal_ids": [str(previous.id)],
                    "superseded_by": str(proposal.id),
                },
            )
        await crud.audit(
            db,
            host_id,
            "proposal.auto_accept" if auto_accept else "proposal.create",
            {
                "session_id": str(session_id),
                "proposal_id": str(proposal.id),
                "seq": next_seq,
            },
        )
        proposal_schema = proposal_to_schema(proposal)
        events: list[ServerEventMessage] = []
        for previous in expired:
            events.append(
                ProposalUpdatedMessage(
                    session_id=str(session_id),
                    version=version,
                    proposal=proposal_to_schema(previous),
                )
            )
        for previous in superseded:
            events.append(
                ProposalUpdatedMessage(
                    session_id=str(session_id),
                    version=version,
                    proposal=proposal_to_schema(previous),
                )
            )
        events.append(
            ProposalCreatedMessage(
                session_id=str(session_id),
                version=version,
                proposal=proposal_schema,
            )
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return proposal_schema, events


async def list_proposals(
    db: AsyncSession, session_id: uuid.UUID
) -> tuple[ProposalListResponse, list[ServerEventMessage]]:
    expired, version = await _resolve_expired_pending(db, session_id)
    events = (
        _expired_events(session_id, version, expired)
        if expired and version is not None
        else []
    )
    result = await db.execute(
        select(Proposal)
        .where(Proposal.session_id == session_id)
        .order_by(Proposal.seq.desc())
        .limit(settings.proposal_list_limit)
        .execution_options(populate_existing=True)
    )
    proposals = [proposal_to_schema(row) for row in result.scalars().all()]
    return ProposalListResponse(proposals=proposals), events


async def current_proposals(
    db: AsyncSession, session_id: uuid.UUID
) -> tuple[ProposalCurrentResponse, list[ServerEventMessage]]:
    expired, version = await _resolve_expired_pending(db, session_id)
    events = (
        _expired_events(session_id, version, expired)
        if expired and version is not None
        else []
    )
    now = _now()
    session = await db.scalar(
        select(SessionModel)
        .where(SessionModel.id == session_id)
        .execution_options(populate_existing=True)
    )
    if session is None:
        raise RouteControlError(404, "session_not_found", "Session not found")
    if session.status != "active":
        raise RouteControlError(409, "session_ended", "Session is no longer active")

    pending_result = await db.execute(
        select(Proposal)
        .where(
            Proposal.session_id == session_id,
            Proposal.status == "pending",
            Proposal.expires_at > now,
        )
        .order_by(Proposal.seq.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    pending = pending_result.scalar_one_or_none()
    accepted: Proposal | None = None
    if session.active_proposal_id is not None:
        accepted_result = await db.execute(
            select(Proposal)
            .where(
                Proposal.id == session.active_proposal_id,
                Proposal.session_id == session_id,
                Proposal.status == "accepted",
            )
            .execution_options(populate_existing=True)
        )
        accepted = accepted_result.scalar_one_or_none()
    return (
        ProposalCurrentResponse(
            pending=proposal_to_schema(pending) if pending is not None else None,
            accepted=proposal_to_schema(accepted) if accepted is not None else None,
        ),
        events,
    )


async def decide_proposal(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    proposal_id: uuid.UUID,
    actor_id: uuid.UUID,
    decision: Literal["accepted", "declined"],
    graph_sha: str,
) -> tuple[ProposalResponse, list[ServerEventMessage]]:
    try:
        await _lock_active_session(db, session_id)
        now = _now()
        conditions = [
            Proposal.id == proposal_id,
            Proposal.session_id == session_id,
            Proposal.status == "pending",
            Proposal.expires_at > now,
        ]
        if decision == "accepted":
            conditions.append(Proposal.graph_sha == graph_sha)
        result = await db.execute(
            update(Proposal)
            .where(*conditions)
            .values(status=decision, decided_at=now, decided_by=actor_id)
            .returning(Proposal)
            .execution_options(synchronize_session=False)
        )
        proposal: Proposal | None = result.scalar_one_or_none()
        if proposal is not None:
            extra = (
                {"active_proposal_id": proposal.id}
                if decision == "accepted"
                else None
            )
            version = await _bump_session_version(
                db, session_id, now, extra_values=extra
            )
            if version is None:
                raise RouteControlError(
                    409, "session_ended", "Session is no longer active"
                )
            await crud.audit(
                db,
                actor_id,
                f"proposal.{decision}",
                {"session_id": str(session_id), "proposal_id": str(proposal.id)},
            )
            schema = proposal_to_schema(proposal)
            event = ProposalUpdatedMessage(
                session_id=str(session_id), version=version, proposal=schema
            )
            await db.commit()
            return schema, [event]
    except Exception:
        await db.rollback()
        raise

    existing = await _classify_failed_transition(
        db, proposal_id=proposal_id, session_id=session_id, now=now
    )
    existing_status = existing.status
    existing_schema = proposal_to_schema(existing)
    existing_graph_sha = existing.graph_sha
    await db.rollback()
    if existing_status == decision:
        return existing_schema, []
    if (
        existing_status == "pending"
        and decision == "accepted"
        and existing_graph_sha != graph_sha
    ):
        raise RouteControlError(
            409, "graph_changed", "Graph changed since proposal was created"
        )
    raise RouteControlError(
        409,
        "invalid_transition",
        f"Cannot accept/decline proposal in state {existing_status}",
    )


async def withdraw_proposal(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    proposal_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> tuple[ProposalResponse, list[ServerEventMessage]]:
    try:
        await _lock_active_session(db, session_id)
        now = _now()
        result = await db.execute(
            update(Proposal)
            .where(
                Proposal.id == proposal_id,
                Proposal.session_id == session_id,
                Proposal.status == "pending",
                Proposal.expires_at > now,
            )
            .values(status="withdrawn", decided_at=now, decided_by=actor_id)
            .returning(Proposal)
            .execution_options(synchronize_session=False)
        )
        proposal: Proposal | None = result.scalar_one_or_none()
        if proposal is not None:
            version = await _bump_session_version(db, session_id, now)
            if version is None:
                raise RouteControlError(
                    409, "session_ended", "Session is no longer active"
                )
            await crud.audit(
                db,
                actor_id,
                "proposal.withdraw",
                {"session_id": str(session_id), "proposal_id": str(proposal.id)},
            )
            schema = proposal_to_schema(proposal)
            event = ProposalUpdatedMessage(
                session_id=str(session_id), version=version, proposal=schema
            )
            await db.commit()
            return schema, [event]
    except Exception:
        await db.rollback()
        raise

    existing = await _classify_failed_transition(
        db, proposal_id=proposal_id, session_id=session_id, now=now
    )
    existing_status = existing.status
    await db.rollback()
    raise RouteControlError(
        409,
        "invalid_transition",
        f"Cannot withdraw proposal in state {existing_status}",
    )


async def update_auto_accept(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    guest_id: uuid.UUID,
    enabled: bool,
) -> tuple[SessionSettingsResponse, list[ServerEventMessage]]:
    now = _now()
    try:
        result = await db.execute(
            update(SessionModel)
            .where(
                SessionModel.id == session_id,
                SessionModel.status == "active",
                SessionModel.guest_id == guest_id,
            )
            .values(
                auto_accept_host_proposals=enabled,
                version=SessionModel.version + 1,
                updated_at=now,
            )
            .returning(SessionModel.version)
            .execution_options(synchronize_session=False)
        )
        version: int | None = result.scalar_one_or_none()
        if version is None:
            raise RouteControlError(
                409, "session_ended", "Session is no longer active"
            )
        await crud.audit(
            db,
            guest_id,
            "session.settings.auto_accept",
            {"session_id": str(session_id), "enabled": enabled},
        )
        settings_schema = SessionSettingsResponse(
            auto_accept_host_proposals=enabled
        )
        event = SettingsUpdatedMessage(
            session_id=str(session_id), version=version, settings=settings_schema
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return settings_schema, [event]


async def build_snapshot(
    db: AsyncSession, *, routing: RoutingService, session_id: uuid.UUID
) -> tuple[SnapshotMessage, list[ServerEventMessage]]:
    expired, version = await _resolve_expired_pending(db, session_id)
    events = (
        _expired_events(session_id, version, expired)
        if expired and version is not None
        else []
    )
    session = await db.scalar(
        select(SessionModel)
        .where(SessionModel.id == session_id)
        .execution_options(populate_existing=True)
    )
    if session is None:
        raise RouteControlError(404, "session_not_found", "Session not found")
    if session.status != "active":
        raise RouteControlError(409, "session_ended", "Session is no longer active")

    snapshot_now = _now()
    closure_result = await db.execute(
        select(Closure)
        .where(
            Closure.session_id == session_id,
            Closure.removed_at.is_(None),
            or_(Closure.expires_at.is_(None), Closure.expires_at > snapshot_now),
        )
        .order_by(Closure.created_at, Closure.id)
    )
    closures = await _closure_schemas(
        routing, list(closure_result.scalars().all())
    )

    pending_result = await db.execute(
        select(Proposal)
        .where(
            Proposal.session_id == session_id,
            Proposal.status == "pending",
            Proposal.expires_at > snapshot_now,
        )
        .order_by(Proposal.seq.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    pending = pending_result.scalar_one_or_none()
    accepted: Proposal | None = None
    if session.active_proposal_id is not None:
        accepted_result = await db.execute(
            select(Proposal)
            .where(
                Proposal.id == session.active_proposal_id,
                Proposal.session_id == session_id,
                Proposal.status == "accepted",
            )
            .execution_options(populate_existing=True)
        )
        accepted = accepted_result.scalar_one_or_none()

    snapshot = SnapshotMessage(
        session_id=str(session.id),
        status=session.status,
        version=session.version,
        host_id=str(session.host_id),
        guest_id=str(session.guest_id) if session.guest_id else None,
        closures=closures,
        pending_proposal=proposal_to_schema(pending) if pending is not None else None,
        accepted_proposal=(
            proposal_to_schema(accepted) if accepted is not None else None
        ),
        settings=SessionSettingsResponse(
            auto_accept_host_proposals=session.auto_accept_host_proposals
        ),
    )
    return snapshot, events
