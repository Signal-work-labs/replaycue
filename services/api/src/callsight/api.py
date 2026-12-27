"""HTTP API application assembly. Thin wrapper over callsight.service and modular routers."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from minio.error import MinioException
from starlette.middleware.sessions import SessionMiddleware
from urllib3.exceptions import HTTPError as Urllib3Error

from . import __version__, auth, email_auth, sso
from .config import Settings
from .deps import require_admin, require_ingest, require_key  # re-exported for test overrides
from .migrate import migrate
from .providers.gemini_llm import gemini_embed  # re-exported for test overrides
from .providers.ollama_llm import ollama_embed  # re-exported for test overrides
from .routers import (
    analytics, calls, coaching, connectors, deals, health, imports, platform as platform_admin, reviews, saved_views, settings,
)

MAX_UPLOAD_BYTES = 500 * 1024 * 1024  # about 8 hours of 128 kbps mp3
MAX_BODY_BYTES = 10 * 1024 * 1024  # every other request; a long call's transcript is well under 1 MB
UPLOAD_PATH = "/v1/calls/upload"

_DEFAULT_STATIC = Path(__file__).parent / "static"


def _static_dir() -> Path:
    configured = Settings.from_env().static_dir
    return Path(configured) if configured else _DEFAULT_STATIC


@asynccontextmanager
async def lifespan(_app: FastAPI):
    cfg = Settings.from_env()
    if cfg.database_url:
        migrate(cfg.database_url)
    yield


class BodySizeLimit:
    """Reject oversized request bodies while they arrive, before they are spooled to disk:
    by Content-Length when the client sends one, otherwise by counting bytes as they stream in."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = MAX_UPLOAD_BYTES if scope["path"] == UPLOAD_PATH else MAX_BODY_BYTES
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            response = JSONResponse({"detail": f"Request body larger than {limit // 2**20} MB"}, status_code=413)
            return await response(scope, receive, send)
        if scope["path"] == UPLOAD_PATH:
            # FastAPI parses the body before running dependencies, so without this an anonymous
            # client could make the server read and spool a 500 MB upload before being rejected.
            try:
                override = app.dependency_overrides.get(require_key)  # tests stub auth this way
                if override is not None:
                    require_ingest(override())
                else:
                    principal = await anyio.to_thread.run_sync(require_key, Request(scope))
                    require_ingest(principal)
            except HTTPException as exc:
                response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
                return await response(scope, receive, send)
        received = 0

        async def counting_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:  # FastAPI re-raises HTTPException from body parsing as-is
                    raise HTTPException(status_code=413, detail=f"Request body larger than {limit // 2**20} MB")
            return message

        await self.app(scope, counting_receive, send)


app = FastAPI(title="ReplayCue", version=__version__, lifespan=lifespan)
_startup_settings = Settings.from_env()

if _startup_settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(_startup_settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.add_middleware(BodySizeLimit)
# Added last = outermost, so the session is decoded before BodySizeLimit authenticates uploads.
app.add_middleware(
    SessionMiddleware,
    secret_key=auth._link_secret(_startup_settings.secret_key).decode(),
    session_cookie="callsight_session",
    max_age=sso.SESSION_HOURS * 3600,
    same_site="lax",
    https_only=_startup_settings.public_url.startswith("https://"),
)

app.include_router(sso.router)
app.include_router(email_auth.router)
app.include_router(platform_admin.router)
app.include_router(health.router)
app.include_router(calls.router)
app.include_router(deals.router)
app.include_router(reviews.router)
app.include_router(coaching.router)
app.include_router(saved_views.router)
app.include_router(imports.router)
app.include_router(analytics.router)
app.include_router(settings.router)
app.include_router(connectors.router)

log = logging.getLogger("callsight.api")
if (sso.enabled(_startup_settings) or _startup_settings.super_admin_emails) and not _startup_settings.secret_key:
    log.warning("CALLSIGHT_SECRET_KEY is not set: sign-in sessions will end whenever the API restarts")


@app.exception_handler(MinioException)
@app.exception_handler(Urllib3Error)
async def storage_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    """Object storage down, full or misconfigured: a clear 503 instead of a stack trace."""
    log.error("recording storage error: %s", exc)
    return JSONResponse({"detail": "Recording storage is unavailable; try again later"}, status_code=503)


_assets_dir = _static_dir() / "assets"
if _assets_dir.is_dir():
    app.mount("/assets", StaticFiles(directory=str(_assets_dir)), name="assets")


# Serve only the checked-in, fictional landing-page previews. Do not mount
# a general-purpose image directory or expose uploaded call recordings.
def _landing_preview(filename: str, media_type: str) -> FileResponse:
    path = _static_dir() / "images" / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Landing preview not found")
    return FileResponse(path, media_type=media_type)


@app.get("/images/replaycue-call.png", include_in_schema=False)
def landing_preview_image() -> FileResponse:
    return _landing_preview("replaycue-call.png", "image/png")


@app.get("/images/replaycue-demo-library.jpg", include_in_schema=False)
def landing_demo_library() -> FileResponse:
    return _landing_preview("replaycue-demo-library.jpg", "image/jpeg")


@app.get("/images/replaycue-demo-review.jpg", include_in_schema=False)
def landing_demo_review() -> FileResponse:
    return _landing_preview("replaycue-demo-review.jpg", "image/jpeg")


@app.get("/images/replaycue-demo-inbox.jpg", include_in_schema=False)
def landing_demo_inbox() -> FileResponse:
    return _landing_preview("replaycue-demo-inbox.jpg", "image/jpeg")


@app.get("/robots.txt", include_in_schema=False)
def robots() -> FileResponse:
    path = _static_dir() / "robots.txt"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Robots file not found")
    return FileResponse(path, media_type="text/plain")


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap() -> FileResponse:
    path = _static_dir() / "sitemap.xml"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Sitemap not found")
    return FileResponse(path, media_type="application/xml")


@app.get("/", include_in_schema=False)
def ui() -> FileResponse:
    index = _static_dir() / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="Frontend build not found; build services/web first")
    return FileResponse(index)


__all__ = [
    "MAX_BODY_BYTES",
    "MAX_UPLOAD_BYTES",
    "UPLOAD_PATH",
    "app",
    "gemini_embed",
    "ollama_embed",
    "require_admin",
    "require_key",
]
