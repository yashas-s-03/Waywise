"""Realtime WebSocket protocol message models and typed unions.

These models are the single source of truth for the JSON Schema exported to
``packages/contracts/schema/realtime.json`` and for the TypeScript contracts.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.route_control.schemas import (
    ClosureCreatedMessage,
    ClosureRemovedMessage,
    ProposalCreatedMessage,
    ProposalUpdatedMessage,
    ServerEventMessage,
    SettingsUpdatedMessage,
    SnapshotMessage,
)


class ErrorMessage(BaseModel):
    type: Literal["error"] = "error"
    code: str
    message: str


class PingMessage(BaseModel):
    type: Literal["ping"] = "ping"


class PongMessage(BaseModel):
    type: Literal["pong"] = "pong"


class AuthMessage(BaseModel):
    type: Literal["auth"] = "auth"
    token: str


class GuestPositionMessage(BaseModel):
    """Client -> server guest position update."""

    type: Literal["guest_position"] = "guest_position"
    lat: float
    lng: float
    version: int


class GuestPositionServerMessage(BaseModel):
    """Server -> client fan-out of a guest position update."""

    type: Literal["guest_position"] = "guest_position"
    session_id: str
    lat: float
    lng: float
    version: int
    guest_id: str


ClientMessage = Annotated[
    AuthMessage | PingMessage | GuestPositionMessage,
    Field(discriminator="type"),
]

ServerMessage = Annotated[
    SnapshotMessage
    | ClosureCreatedMessage
    | ClosureRemovedMessage
    | ProposalCreatedMessage
    | ProposalUpdatedMessage
    | SettingsUpdatedMessage
    | PongMessage
    | ErrorMessage
    | GuestPositionServerMessage,
    Field(discriminator="type"),
]

ALL_REALTIME_MESSAGE_MODELS: tuple[type[BaseModel], ...] = (
    # route_control/schemas.py realtime messages
    SnapshotMessage,
    ClosureCreatedMessage,
    ClosureRemovedMessage,
    ProposalCreatedMessage,
    ProposalUpdatedMessage,
    SettingsUpdatedMessage,
    # websocket control messages (client and server)
    AuthMessage,
    PingMessage,
    PongMessage,
    ErrorMessage,
    GuestPositionMessage,
    GuestPositionServerMessage,
)

__all__ = [
    "ALL_REALTIME_MESSAGE_MODELS",
    "AuthMessage",
    "ClientMessage",
    "ClosureCreatedMessage",
    "ClosureRemovedMessage",
    "ErrorMessage",
    "GuestPositionMessage",
    "GuestPositionServerMessage",
    "PingMessage",
    "PongMessage",
    "ProposalCreatedMessage",
    "ProposalUpdatedMessage",
    "ServerEventMessage",
    "ServerMessage",
    "SettingsUpdatedMessage",
    "SnapshotMessage",
]
