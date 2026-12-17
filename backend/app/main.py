"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.core.config import get_settings
from app.db.database import SessionLocal, init_db
from app.services.hindsight_memory import get_memory_service
from app.services.kb_loader import seed_kb_into_memory


def _startup_seed() -> None:
    init_db()
    db = SessionLocal()
    try:
        seed_kb_into_memory(db)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await anyio.to_thread.run_sync(_startup_seed)
    try:
        yield
    finally:
        await get_memory_service().aclose()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="AI-Powered Incident Response Agent with Hindsight Long-Term Memory and Groq Investigation",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    return app


app = create_app()
