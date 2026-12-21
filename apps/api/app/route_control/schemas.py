"""Pydantic request, response, and realtime message schemas for route control."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import settings

PointKind = Literal["origin", "via", "destination"]
PROPOSAL_NOTE_MAX_LENGTH = 280
ProposalStatus = Literal[
    "pending", "accepted", "declined", "expired", "superseded", "withdrawn"
]


class Coordinate(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    lon: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)


class SnappedViaResult(BaseModel):
    kind: PointKind
    via_index: int | None
    edge_id: str
    node_id: int
    edge_distance_m: float
    node_distance_m: float


class ProposalResult(BaseModel):
    polyline6: str
    edge_ids: list[str]
    distance_m: float
    duration_s: float
    snapped_via: list[SnappedViaResult]


class ClosureCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edge_id: str = Field(min_length=1)
    label: str = Field(min_length=1, max_length=80)
    expires_at: datetime | None = None

    @field_validator("label")
    @classmethod
    def _nonblank_label(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("label must not be blank")
        return value

    @field_validator("expires_at")
    @classmethod
    def _future_aware_expiry(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("expires_at must include a timezone")
        if value <= datetime.now(UTC):
            raise ValueError("expires_at must be in the future")
        return value


class ClosureResponse(BaseModel):
    id: str
    session_id: str
    edge_ids: list[str]
    # Precision-6 polylines aligned with edge_ids, computed from the loaded
    # graph at read time; empty when any edge is unavailable in that graph.
    edge_polylines: list[str]
    label: str
    created_by: str
    created_at: datetime
    expires_at: datetime | None
    removed_at: datetime | None
    graph_sha: str


class ClosureListResponse(BaseModel):
    closures: list[ClosureResponse]


class ProposalCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin: Coordinate
    destination: Coordinate
    via_points: list[Coordinate] = Field(default_factory=list)
    blocked_edge_ids: list[str] = Field(default_factory=list)
    use_closures: bool = True
    note: str = Field(default="", max_length=PROPOSAL_NOTE_MAX_LENGTH)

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
            raise ValueError(f"At most {max_blocked} blocked_edge_ids are allowed")
        return value


class ProposalResponse(BaseModel):
    id: str
    session_id: str
    seq: int
    created_by: str
    origin: Coordinate
    destination: Coordinate
    via_points: list[Coordinate]
    blocked_edge_ids: list[str]
    result: ProposalResult
    note: str
    status: ProposalStatus
    auto_accepted: bool
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    decided_by: str | None
    graph_sha: str


class ProposalListResponse(BaseModel):
    proposals: list[ProposalResponse]


class ProposalCurrentResponse(BaseModel):
    pending: ProposalResponse | None
    accepted: ProposalResponse | None


class AutoAcceptSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_accept_host_proposals: bool


class SessionSettingsResponse(BaseModel):
    auto_accept_host_proposals: bool


# ── Realtime server message schemas ───────────────────────────────────────


class SessionEventBase(BaseModel):
    session_id: str
    version: int


class ClosureCreatedMessage(SessionEventBase):
    type: Literal["closure.created"] = "closure.created"
    closure: ClosureResponse


class ClosureRemovedMessage(SessionEventBase):
    type: Literal["closure.removed"] = "closure.removed"
    closure: ClosureResponse


class ProposalCreatedMessage(SessionEventBase):
    type: Literal["proposal.created"] = "proposal.created"
    proposal: ProposalResponse


class ProposalUpdatedMessage(SessionEventBase):
    type: Literal["proposal.updated"] = "proposal.updated"
    proposal: ProposalResponse


class SettingsUpdatedMessage(SessionEventBase):
    type: Literal["settings.updated"] = "settings.updated"
    settings: SessionSettingsResponse


ServerEventMessage = (
    ClosureCreatedMessage
    | ClosureRemovedMessage
    | ProposalCreatedMessage
    | ProposalUpdatedMessage
    | SettingsUpdatedMessage
)


class SnapshotMessage(BaseModel):
    type: Literal["snapshot"] = "snapshot"
    session_id: str
    status: str
    version: int
    host_id: str
    guest_id: str | None = None
    closures: list[ClosureResponse] = Field(default_factory=list)
    pending_proposal: ProposalResponse | None = None
    accepted_proposal: ProposalResponse | None = None
    settings: SessionSettingsResponse
