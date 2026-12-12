"""Async SQLAlchemy engine. Sessions arrive in a later step."""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def create_engine(url: str) -> AsyncEngine:
    """Open a pool that checks the connection before lending it out.

    MySQL 8 caching_sha2_password needs the server RSA key on a non-TLS
    Docker network. asyncmy refuses that exchange unless this flag is set.
    """
    return create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"allow_public_key_retrieval": True},
    )
