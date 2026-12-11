"""Type surface used by the worker logging hooks."""

class CeleryConf:
    worker_hijack_root_logger: bool

class Celery:
    conf: CeleryConf

    def __init__(self, main: str, broker: str = "") -> None: ...
