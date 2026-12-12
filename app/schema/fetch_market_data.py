from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

Params = dict[str, str | int]


class HttpResponse:
    """Status, headers, and a JSON body. Adapts both requests and test fakes."""

    def __init__(self, status_code: int, headers: Mapping[str, str], payload: object) -> None:
        self.status_code = status_code
        self.headers = headers
        self._payload = payload

    def json(self) -> object:
        if isinstance(self._payload, BaseException):
            raise self._payload
        return self._payload


class HttpSession:
    """HTTP GET plus close. Tests pass their own object with this shape."""

    def get(
        self,
        url: str,
        params: Params,
        headers: Mapping[str, str],
        timeout: float,
    ) -> HttpResponse:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


@dataclass(frozen=True)
class CliArgs:
    start_date: str
    end_date: str
    symbols: str
    out: Path
    manifest: Path
    max_attempts: int
    min_interval_seconds: float
    weekend_policy: str
    plan_label: str
    skip_gitignore_check: bool


@dataclass(frozen=True)
class Ready:
    args: CliArgs
    api_key: str
    base_url: str
    start: date
    end: date
    symbols: list[str]


@dataclass(frozen=True)
class Call:
    session: HttpSession
    api_key: str
    max_attempts: int
    sleep: Callable[[float], None]


@dataclass(frozen=True)
class Window:
    start: date
    end: date
    expected: set[date]
    weekend_policy: str
