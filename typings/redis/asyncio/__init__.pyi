"""Typed surface for the readiness client."""

class Redis:
    @classmethod
    def from_url(
        cls,
        url: str,
        socket_connect_timeout: float = 2,
        socket_timeout: float = 2,
    ) -> Redis: ...
    async def ping(self) -> bool: ...
    async def aclose(self) -> None: ...
