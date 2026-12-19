from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.invites import router as invites_router
from app.api.sessions import router as sessions_router
from app.api.websocket import router as websocket_router
from app.core.config import settings
from app.core.logging import RequestIdMiddleware, setup_logging

setup_logging()


def create_app() -> FastAPI:
    app = FastAPI(title="Waywise API", version="0.1.0")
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
    app.include_router(websocket_router)

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/ready")
    async def ready() -> dict:
        return {"status": "ready"}

    return app


app = create_app()
