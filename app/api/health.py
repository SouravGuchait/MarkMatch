"""Process and dependency checks."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.db import create_engine
from app.core.redis import create_client

_logger = logging.getLogger("markmatch.api")


@dataclass
class Connections:
    """Clients opened for the life of the process."""

    engine: AsyncEngine | None = None
    redis: Redis | None = None


connections = Connections()


@asynccontextmanager
async def lifespan(_application: FastAPI) -> AsyncGenerator[None]:
    """Open MySQL and Redis when their URLs are set, then close them."""
    settings = Settings()
    connections.engine = _optional_engine(settings.async_database_url)
    connections.redis = _optional_redis(settings.redis_url)
    try:
        yield
    finally:
        await _close_connections()


def install(application: FastAPI) -> None:
    """Attach health routes and the CORS allow-list."""
    router = APIRouter()
    router.add_api_route("/health", health, methods=["GET"])
    router.add_api_route("/ready", ready, methods=["GET"])
    application.include_router(router)
    origins = _origins(Settings().cors_origins)
    if origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        )


async def health() -> dict[str, str]:
    """Report that the process is serving requests."""
    return {"status": "ok"}


async def ready() -> JSONResponse:
    """Report MySQL, Redis, and the broker. Pinecone does not gate readiness."""
    settings = Settings()
    mysql, redis_status, broker, pinecone = await asyncio.gather(
        check_mysql(connections.engine),
        check_redis(connections.redis),
        check_broker(settings.amqp_url),
        check_pinecone(settings.pinecone_api_key, settings.pinecone_index),
    )
    status = _ready_status(mysql, redis_status, broker)
    body = {
        "status": status,
        "mysql": mysql,
        "redis": redis_status,
        "broker": broker,
        "pinecone": pinecone,
    }
    code = 200 if status == "ok" else 503
    return JSONResponse(status_code=code, content=body)


async def check_mysql(engine: AsyncEngine | None) -> str:
    """Run SELECT 1, or report down when the engine was not opened."""
    if engine is None:
        return "down"
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception as exc:
        _log_failure("mysql", exc)
        return "down"
    return "ok"


async def check_redis(client: Redis | None) -> str:
    """Ping Redis, or report down when the client was not opened."""
    if client is None:
        return "down"
    try:
        await client.ping()
    except Exception as exc:
        _log_failure("redis", exc)
        return "down"
    return "ok"


async def check_broker(url: str) -> str:
    """Open an AMQP connection, or report down when the URL is empty."""
    if not url:
        return "down"
    try:
        await asyncio.to_thread(_connect_broker, url)
    except Exception as exc:
        _log_failure("broker", exc)
        return "down"
    return "ok"


async def check_pinecone(api_key: str, index_name: str) -> str:
    """Ask Pinecone for index stats. A miss does not fail readiness."""
    if not api_key or not index_name:
        return "skipped"
    try:
        await _check_pinecone_index(api_key, index_name)
    except Exception as exc:
        _log_failure("pinecone", exc)
        return "unreachable"
    return "ok"


async def _check_pinecone_index(api_key: str, index_name: str) -> None:
    async with httpx.AsyncClient(timeout=2) as client:
        response = await client.get(
            f"https://api.pinecone.io/indexes/{index_name}",
            headers={"Api-Key": api_key, "X-Pinecone-API-Version": "2025-10"},
        )
        response.raise_for_status()


def _ready_status(mysql: str, redis_status: str, broker: str) -> str:
    if mysql == "ok" and redis_status == "ok" and broker == "ok":
        return "ok"
    return "down"


def _optional_engine(url: str) -> AsyncEngine | None:
    if not url:
        return None
    return create_engine(url)


def _optional_redis(url: str) -> Redis | None:
    if not url:
        return None
    return create_client(url)


async def _close_connections() -> None:
    client = connections.redis
    engine = connections.engine
    connections.redis = None
    connections.engine = None
    if client is not None:
        await client.aclose()
    if engine is not None:
        await engine.dispose()


def _origins(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def _connect_broker(url: str) -> None:
    from kombu import Connection

    connection = Connection(url)
    connection.ensure_connection(max_retries=0, timeout=2, interval_start=0, interval_step=0)
    connection.release()


def _log_failure(component: str, exc: Exception) -> None:
    _logger.error(
        "ready check failed component=%s error=%s",
        component,
        type(exc).__name__,
    )
