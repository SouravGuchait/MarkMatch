"""Type surface for the Celery signals this package connects."""

from collections.abc import Callable
from typing import TypeVar

_F = TypeVar("_F", bound=Callable[..., None])

class Signal:
    def connect(self, fun: _F) -> _F: ...

setup_logging: Signal
task_failure: Signal
task_retry: Signal
