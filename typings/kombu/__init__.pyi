"""Broker connection surface used by the readiness check."""

class Connection:
    def __init__(self, hostname: str = "") -> None: ...
    def ensure_connection(
        self,
        max_retries: int = 0,
        timeout: int = 0,
        interval_start: float = 0,
        interval_step: float = 0,
    ) -> Connection: ...
    def release(self) -> None: ...
