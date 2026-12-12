"""Readiness routes do not call live services."""

from collections.abc import Awaitable, Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from fastapi.testclient import TestClient as Response

from app.api import health
from app.api.main import app


def _json_object(response: Response) -> dict[str, object]:
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("ASYNC_DATABASE_URL", "")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("AMQP_URL", "")
    monkeypatch.setenv("CORS_ORIGINS", "")
    with TestClient(app) as test_client:
        yield test_client


def test_health_stays_up_when_checks_fail(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health, "check_mysql", _probe("down"))
    monkeypatch.setattr(health, "check_redis", _probe("down"))
    monkeypatch.setattr(health, "check_broker", _probe("down"))
    monkeypatch.setattr(health, "check_pinecone", _probe("unreachable"))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_reports_mysql_down(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, mysql="down", redis_status="ok", broker="ok", pinecone="skipped")
    response = client.get("/ready")
    assert response.status_code == 503
    assert _json_object(response)["mysql"] == "down"


def test_ready_reports_redis_down(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, mysql="ok", redis_status="down", broker="ok", pinecone="skipped")
    response = client.get("/ready")
    assert response.status_code == 503
    assert _json_object(response)["redis"] == "down"


def test_ready_reports_broker_down(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, mysql="ok", redis_status="ok", broker="down", pinecone="skipped")
    response = client.get("/ready")
    assert response.status_code == 503
    assert _json_object(response)["broker"] == "down"


def test_ready_ignores_pinecone_timeout(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch(monkeypatch, mysql="ok", redis_status="ok", broker="ok", pinecone="unreachable")
    response = client.get("/ready")
    assert response.status_code == 200
    body = _json_object(response)
    assert body["status"] == "ok"
    assert body["pinecone"] == "unreachable"


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    *,
    mysql: str,
    redis_status: str,
    broker: str,
    pinecone: str,
) -> None:
    monkeypatch.setattr(health, "check_mysql", _probe(mysql))
    monkeypatch.setattr(health, "check_redis", _probe(redis_status))
    monkeypatch.setattr(health, "check_broker", _probe(broker))
    monkeypatch.setattr(health, "check_pinecone", _probe(pinecone))


def _probe(value: str) -> Callable[..., Awaitable[str]]:
    async def check(*_args: object) -> str:
        return value

    return check
