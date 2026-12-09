"""Biometric service: face check for account recovery. Off unless BIOMETRIC_ENABLED=true; see docs/biometric-recovery.md."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

from app.api import biometric_error, router, store_error
from app.config import ConfigurationError, Settings
from app.models import MODEL_ID, ModelIntegrityError
from app.service import BiometricError, BiometricService
from app.store import MemoryStore, MongoStore, StoreUnavailableError

_LOGGER = logging.getLogger("biometric-service")


PURGE_INTERVAL_SECONDS = 24 * 3600


async def _purge_once(app: FastAPI) -> None:
    service = app.state.service
    if service is None:
        return
    try:
        removed = await run_in_threadpool(service.purge_unused)
        if removed:
            _LOGGER.info("retention purge removed %d unused templates", removed)
    except StoreUnavailableError:
        _LOGGER.warning("retention purge skipped: store unavailable")


async def _purge_loop(app: FastAPI) -> None:
    while True:
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)
        await _purge_once(app)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """Retention: templates unused for BIOMETRIC_RETENTION_DAYS are deleted at start, then daily."""
    await _purge_once(app)
    task = asyncio.create_task(_purge_loop(app))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def build_app(settings: Settings | None = None, engine=None, store=None) -> FastAPI:
    app = FastAPI(title="biometric-service", version="1.0.0", docs_url=None, redoc_url=None, lifespan=_lifespan)
    app.state.unavailable = None
    app.state.service = None
    try:
        app.state.settings = settings = settings or Settings.from_env()
    except ConfigurationError as error:
        # Production without approvals, or a missing key: the process refuses to serve.
        raise SystemExit(f"biometric-service refused to start: {error}") from error
    if not settings.enabled:
        app.state.unavailable = ("BIOMETRIC_DISABLED", "Face check is not offered on this server.")
    else:
        try:
            if engine is None:
                from app.vision import FaceEngine

                engine = FaceEngine(settings.model_dir)
            if store is None:
                if settings.mongo_uri:
                    store = MongoStore(settings.mongo_uri)
                    store.ensure_indexes()
                else:
                    _LOGGER.warning("No BIOMETRIC_MONGO_URI: templates are kept in memory only (development).")
                    store = MemoryStore()
            app.state.service = BiometricService(settings, store, engine)
        except ModelIntegrityError as error:
            _LOGGER.error("model integrity check failed: %s", error)
            app.state.unavailable = ("MODEL_INTEGRITY_FAILED", "The face model failed its integrity check.")
        except StoreUnavailableError:
            app.state.unavailable = ("STORE_UNAVAILABLE", "The face check is temporarily unavailable.")
    app.state.store = store

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Step-Up-Token"],
        )
    app.include_router(router)
    app.add_exception_handler(BiometricError, biometric_error)
    app.add_exception_handler(StoreUnavailableError, store_error)

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health() -> dict:
        state = "DISABLED" if not settings.enabled else ("UNAVAILABLE" if app.state.unavailable else "READY")
        reason = app.state.unavailable[0] if app.state.unavailable else None
        return {"status": "UP", "biometric": state, "reason": reason, "modelId": MODEL_ID}

    return app


app = build_app()
