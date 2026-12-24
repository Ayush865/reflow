"""HTTP API. Handlers translate requests to services; no Spark runs in this process."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import OperationalError

from reflow.api import catalog, demo, planning, runs, system
from reflow.domain.errors import ReflowError
from reflow.log import configure
from reflow.services.container import Services
from reflow.settings import Settings, get_settings

log = logging.getLogger("reflow.api")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.services = Services(settings)
        # Fail at startup on a broken manifest instead of on somebody's first plan.
        app.state.services.sync_registry()
        yield

    app = FastAPI(
        title="Reflow",
        version="0.1.0",
        summary="Impact analysis and certified selective recomputation for partitioned lakehouses",
        lifespan=lifespan,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "Idempotency-Key"],
        )

    @app.middleware("http")
    async def same_site_only(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Without a login, a page from anywhere could otherwise drive this API in a browser.

        The host check stops names that were rebound to 127.0.0.1. The origin check stops plain
        cross-site POSTs, which browsers send without asking.
        """
        origin = request.headers.get("origin")
        same = origin is None or urlsplit(origin).netloc == request.headers.get("host")
        reason = None
        if request.url.hostname not in settings.allowed_hosts:
            reason = f"Host '{request.url.hostname}' is not in REFLOW_ALLOWED_HOSTS."
        elif request.method not in ("GET", "HEAD", "OPTIONS") and not (
            same or origin in settings.cors_origins
        ):
            reason = f"Requests from {origin} may not change anything here."
        if reason:
            body = {"code": "forbidden_origin", "message": reason, "details": {}}
            return JSONResponse({"error": body}, status_code=403)
        return await call_next(request)

    @app.exception_handler(ReflowError)
    async def known_error(_: Request, exc: ReflowError) -> JSONResponse:
        body = {"code": exc.code, "message": exc.message, "details": exc.details}
        return JSONResponse({"error": body}, status_code=exc.http_status)

    @app.exception_handler(RequestValidationError)
    async def malformed(_: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [
            {"field": ".".join(map(str, e["loc"][1:])) or "body", "message": e["msg"]}
            for e in exc.errors()
        ]
        summary = "; ".join(f"{p['field']}: {p['message']}" for p in problems)
        body = {"code": "invalid_request", "message": summary, "details": {"problems": problems}}
        return JSONResponse({"error": body}, status_code=422)

    @app.exception_handler(OperationalError)
    async def database_down(_: Request, exc: OperationalError) -> JSONResponse:
        log.error("Database error: %s", exc)
        body = {"code": "infrastructure_error", "message": "The database is unreachable."}
        return JSONResponse({"error": {**body, "details": {}}}, status_code=503)

    app.include_router(system.router)
    for module in (catalog, planning, runs, demo):
        app.include_router(module.router, prefix="/api/v1")
    app.include_router(system.api, prefix="/api/v1")
    return app
