"""FastAPI entrypoint for TownTube backend."""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, services
from .config import get_settings
from .db import SessionLocal, init_db
from .logging_conf import setup_logging
from .routers import auth as auth_router
from .routers import publications as publications_router
from .routers import settings as settings_router
from .security import auth_required, encryption_configured
from .storage import StorageError, cleanup_orphan_parts
from .youtube_api import YouTubeError

logger = logging.getLogger("towntube.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    setup_logging()
    init_db()
    cleanup_orphan_parts()
    s = get_settings()
    logger.info(
        "backend started version=%s simulation=%s google_configured=%s encryption_key=%s auth=%s embed_worker=%s",
        __version__,
        s.simulation_mode,
        services.google_configured(),
        encryption_configured(),
        auth_required(),
        s.embed_worker,
    )
    worker_stop: threading.Event | None = None
    worker_thread: threading.Thread | None = None
    if s.embed_worker:
        # Single-service hosting (e.g. Render free): the worker runs in a background thread
        # of this process instead of a separate `python -m app.worker` container.
        from .worker import start_embedded_worker

        worker_thread, worker_stop = start_embedded_worker()
    try:
        yield
    finally:
        if worker_stop is not None:
            worker_stop.set()
        if worker_thread is not None:
            worker_thread.join(timeout=15)
            logger.info("embedded worker stopped alive=%s", worker_thread.is_alive())


def create_app() -> FastAPI:
    app = FastAPI(
        title="TownTube API",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    origins = [o.strip() for o in get_settings().cors_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.exception_handler(services.ServiceError)
    async def _service_error(_request: Request, exc: services.ServiceError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "detail": exc.message},
        )

    @app.exception_handler(StorageError)
    async def _storage_error(_request: Request, exc: StorageError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "detail": exc.message},
        )

    @app.exception_handler(YouTubeError)
    async def _youtube_error(_request: Request, exc: YouTubeError):
        return JSONResponse(
            status_code=502,
            content={"code": exc.code, "message": exc.message, "detail": exc.message},
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, exc: RequestValidationError):
        messages = []
        for err in exc.errors():
            loc = ".".join(str(x) for x in err.get("loc", []) if x not in ("body", "query", "path"))
            msg = str(err.get("msg") or "valeur invalide").replace("Value error, ", "")
            messages.append(f"{loc}: {msg}" if loc else msg)
        message = "; ".join(messages)[:500] or "Requête invalide."
        return JSONResponse(
            status_code=422,
            content={"code": "validation_error", "message": message, "detail": message},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else "Erreur HTTP"
        code = "unauthorized" if exc.status_code == 401 else "http_error"
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": code, "message": detail, "detail": detail},
        )

    @app.exception_handler(Exception)
    async def _unhandled(_request: Request, exc: Exception):
        logger.exception("unhandled error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "code": "internal_error",
                "message": "Erreur interne du serveur. Consultez les logs du backend.",
                "detail": "Erreur interne du serveur.",
            },
        )

    @app.get("/api/health")
    def health() -> dict:
        db_ok = True
        worker_alive = False
        try:
            with SessionLocal() as session:
                session.execute(text("SELECT 1"))
                worker_alive = services.worker_alive(session)
        except Exception:  # noqa: BLE001
            db_ok = False
        s = get_settings()
        return {
            "status": "ok" if db_ok else "degraded",
            "db": db_ok,
            "worker_alive": worker_alive,
            "simulation_mode": s.simulation_mode,
            "version": __version__,
        }

    app.include_router(auth_router.router, prefix="/api")
    app.include_router(publications_router.router, prefix="/api")
    app.include_router(settings_router.router, prefix="/api")

    # Catch-all registered last so every /api/* route above always wins.
    @app.get("/{full_path:path}", include_in_schema=False)
    def frontend_or_not_found(full_path: str):
        return _serve_frontend(full_path)

    return app


def _static_root() -> Path | None:
    raw = get_settings().serve_static_dir.strip()
    if not raw:
        return None
    root = Path(raw).expanduser().resolve()
    if not (root / "index.html").is_file():
        return None
    return root


def _serve_frontend(full_path: str):
    """Serve the static Next.js export (SERVE_STATIC_DIR) so API and UI share one origin."""
    if full_path == "api" or full_path.startswith("api/"):
        raise StarletteHTTPException(status_code=404, detail="Ressource introuvable.")
    root = _static_root()
    if root is None:
        raise StarletteHTTPException(status_code=404, detail="Ressource introuvable.")
    rel = full_path.strip("/")
    if not rel:
        candidates = [root / "index.html"]
    else:
        target = (root / rel).resolve()
        if target != root and root not in target.parents:
            raise StarletteHTTPException(status_code=404, detail="Ressource introuvable.")
        # Next static export emits /calendar.html for /calendar (and possibly /calendar/index.html).
        candidates = [target, root / f"{rel}.html", target / "index.html"]
    for candidate in candidates:
        if candidate.is_file():
            headers: dict[str, str] = {}
            if rel.startswith("_next/static/"):
                headers["Cache-Control"] = "public, max-age=31536000, immutable"
            elif candidate.suffix == ".html":
                headers["Cache-Control"] = "no-cache"
            return FileResponse(candidate, headers=headers)
    not_found = root / "404.html"
    if not_found.is_file():
        return FileResponse(not_found, status_code=404, headers={"Cache-Control": "no-cache"})
    raise StarletteHTTPException(status_code=404, detail="Ressource introuvable.")


app = create_app()
