from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.responses import JSONResponse

from app.api.auth import router as auth_router
from app.api.invites import router as invites_router
from app.api.route_control import router as route_control_router
from app.api.routing import router as routing_router
from app.api.sessions import router as sessions_router
from app.api.websocket import router as websocket_router
from app.core.config import settings
from app.core.logging import RequestIdMiddleware, setup_logging
from app.core.rate_limit import auth_rate_limiter, client_ip_from_request
from app.routing.execution import create_routing_service
from app.route_control.schemas import PROPOSAL_NOTE_MAX_LENGTH
from app.routing.metadata import (
    GraphInfoResponse,
    GraphLimits,
    load_graph_metadata,
    load_graph_sha,
)

setup_logging()


class HealthResponse(BaseModel):
    status: str


@asynccontextmanager
async def lifespan(app: FastAPI):
    service = create_routing_service()
    graph_sha = load_graph_sha(settings.graph_path)
    await service.start()
    app.state.graph_sha = graph_sha
    app.state.routing_service = service
    try:
        yield
    finally:
        app.state.graph_sha = None
        app.state.routing_service = None
        await service.stop()


def create_app() -> FastAPI:
    app = FastAPI(title="Waywise API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth_router)
    app.include_router(sessions_router)
    app.include_router(invites_router)
    app.include_router(routing_router)
    app.include_router(route_control_router)
    app.include_router(websocket_router)

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/ready", response_model=HealthResponse)
    async def ready() -> HealthResponse:
        return HealthResponse(status="ready")

    @app.get(
        "/graph/info",
        response_model=GraphInfoResponse,
        responses={
            status.HTTP_404_NOT_FOUND: {
                "description": "Graph metadata sidecar is missing or invalid"
            }
        },
    )
    async def graph_info() -> GraphInfoResponse:
        metadata = load_graph_metadata(settings.graph_path)
        if metadata is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "graph_metadata_missing",
                    "message": "Graph metadata is not available for the configured graph",
                },
            )
        return GraphInfoResponse(
            **metadata.model_dump(),
            limits=GraphLimits(
                route_max_via_points=settings.route_max_via_points,
                route_max_blocked_edges=settings.route_max_blocked_edges,
                proposal_note_max_length=PROPOSAL_NOTE_MAX_LENGTH,
            ),
        )

    # Auth rate limiting: per client IP, honoring trusted proxies via
    # X-Forwarded-For. Protects /auth/anonymous from brute-force abuse.
    @app.middleware("http")
    async def auth_rate_limit_middleware(request: Request, call_next):
        if request.method == "POST" and request.url.path in {
            "/auth/anonymous",
            "/auth/refresh",
        }:
            peer_ip = request.client.host if request.client else None
            client_ip = client_ip_from_request(
                peer_ip, request.headers, settings.trusted_proxies
            )
            bucket = (
                f"auth:{client_ip}"
                if request.url.path == "/auth/anonymous"
                else f"refresh:{client_ip}"
            )
            limit = (
                settings.auth_anon_rate_limit_per_min
                if request.url.path == "/auth/anonymous"
                else None
            )
            if not auth_rate_limiter.is_allowed(bucket, max_attempts=limit):
                return JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={"detail": "Too many authentication attempts. Try again later."},
                )
        return await call_next(request)

    return app


app = create_app()
