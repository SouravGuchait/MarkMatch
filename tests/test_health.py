"""Readiness routes do not call live services."""

from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
import pytest
from pydantic import TypeAdapter

from app.api import health
from app.api.main import app


def _json_object(response: httpx.Response) -> dict[str, object]:
    return TypeAdapter(dict[str, object]).validate_json(response.content)


@pytest.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv("ASYNC_DATABASE_URL", "")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("AMQP_URL", "")
    monkeypatch.setenv("CORS_ORIGINS", "")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as test_client:
        yield test_client


@pytest.mark.anyio
async def test_health_stays_up_when_checks_fail(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health, "check_mysql", _probe("down"))
    monkeypatch.setattr(health, "check_redis", _probe("down"))
    monkeypatch.setattr(health, "check_broker", _probe("down"))
    monkeypatch.setattr(health, "check_pinecone", _probe("unreachable"))
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.anyio
async def test_ready_reports_mysql_down(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch(monkeypatch, mysql="down", redis_status="ok", broker="ok", pinecone="skipped")
    response = await client.get("/ready")
    assert response.status_code == 503
    assert _json_object(response)["mysql"] == "down"


@pytest.mark.anyio
async def test_ready_reports_redis_down(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch(monkeypatch, mysql="ok", redis_status="down", broker="ok", pinecone="skipped")
    response = await client.get("/ready")
    assert response.status_code == 503
    assert _json_object(response)["redis"] == "down"


@pytest.mark.anyio
async def test_ready_reports_broker_down(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch(monkeypatch, mysql="ok", redis_status="ok", broker="down", pinecone="skipped")
    response = await client.get("/ready")
    assert response.status_code == 503
    assert _json_object(response)["broker"] == "down"


@pytest.mark.anyio
async def test_ready_ignores_pinecone_timeout(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch(monkeypatch, mysql="ok", redis_status="ok", broker="ok", pinecone="unreachable")
    response = await client.get("/ready")
    assert response.status_code == 200
    body = _json_object(response)
    assert body["status"] == "ok"
    assert body["pinecone"] == "unreachable"


def test_pinecone_probe_uses_index_host_and_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"name": "policy-index"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def mock_client(**_kwargs: object) -> httpx.AsyncClient:
        return client

    monkeypatch.setattr(httpx, "AsyncClient", mock_client)

    import asyncio

    asyncio.run(health.check_pinecone("test-key", "policy-index"))
    assert str(requests[0].url) == "https://api.pinecone.io/indexes/policy-index"
    assert requests[0].headers["Api-Key"] == "test-key"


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
