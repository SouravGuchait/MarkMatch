"""Typed TestClient surface used by the API tests."""

from collections.abc import Mapping, Sequence

from starlette.types import ASGIApp

type JSONValue = None | bool | int | float | str | Sequence[JSONValue] | Mapping[str, JSONValue]

class Response:
    status_code: int
    text: str

    def json(self) -> JSONValue: ...

class TestClient:
    def __init__(
        self,
        app: ASGIApp,
        *,
        raise_server_exceptions: bool = True,
    ) -> None: ...
    def __enter__(self) -> TestClient: ...
    def __exit__(self, *args: object) -> None: ...
    def get(self, url: str, **kwargs: object) -> Response: ...
