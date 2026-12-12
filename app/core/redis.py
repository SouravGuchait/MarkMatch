"""Redis client. Rate limits and streams arrive in a later step."""

from redis.asyncio import Redis


def create_client(url: str) -> Redis:
    """Open a client with a short connect and command timeout."""
    return Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
