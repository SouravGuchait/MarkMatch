"""FastAPI application factory."""

from __future__ import annotations

import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from app.api.health import install, lifespan
from app.core.logging import configure_logging, request_id_var

_logger = logging.getLogger("markmatch.api")


def create_app() -> FastAPI:
    """Build the ASGI app and install process logging."""
    configure_logging()
    application = FastAPI(lifespan=lifespan)
    application.middleware("http")(bind_request_id)
    application.add_exception_handler(Exception, unhandled_exception)
    install(application)
    return application


async def bind_request_id(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Store the inbound request id, or a new id when the header is empty."""
    request_id = request.headers.get("x-request-id", "") or str(uuid4())
    token = request_id_var.set(request_id)
    try:
        return await call_next(request)
    finally:
        request_id_var.reset(token)


async def unhandled_exception(request: Request, _exc: Exception) -> JSONResponse:
    """Log an unhandled error without copying the exception text into the response."""
    _logger.exception("unhandled exception on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


app = create_app()
