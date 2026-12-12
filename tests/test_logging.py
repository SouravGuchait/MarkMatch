"""Failure-path tests for dictConfig logging."""

import json
import logging
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app.api.main import unhandled_exception
from app.core.logging import configure_logging, investigation_id_var, redact_text, request_id_var
from app.workers.celery_app import celery_app, log_task_failure

_HANDLER = "markmatch_stderr"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("password=sekret", "password=[REDACTED]"),
        ("Bearer abc.def", "Bearer [REDACTED]"),
        ("api_key=sk-test", "api_key=[REDACTED]"),
        ("https://example.com/reset/token123", "[REDACTED]"),
        ("account_ref=ACC-99", "account_ref=[REDACTED]"),
        ("trade TRD-00042 is fine", "trade TRD-00042 is fine"),
    ],
)
def test_redact_text(raw: str, expected: str) -> None:
    assert redact_text(raw) == expected


def test_log_line_redacts_password(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()
    logging.getLogger("markmatch.test").info("password=sekret")
    error = capsys.readouterr().err
    assert "sekret" not in error
    assert "[REDACTED]" in error


def test_log_json_includes_ids(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()
    request_token = request_id_var.set("req-1")
    investigation_token = investigation_id_var.set("inv-1")
    logging.getLogger("markmatch.test").info("hello")
    request_id_var.reset(request_token)
    investigation_id_var.reset(investigation_token)
    payload = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert payload["request_id"] == "req-1"
    assert payload["investigation_id"] == "inv-1"
    assert payload["message"] == "hello"


def test_missing_context_ids_are_dashes(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()
    request_id_var.set("-")
    investigation_id_var.set("-")
    logging.getLogger("markmatch.test").info("plain")
    payload = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert payload["request_id"] == "-"
    assert payload["investigation_id"] == "-"


def test_configure_logging_replaces_handler() -> None:
    configure_logging()
    configure_logging()
    names = [handler.name for handler in logging.getLogger().handlers]
    assert names.count(_HANDLER) == 1


@pytest.mark.anyio
async def test_unhandled_exception_hides_secret(capsys: pytest.CaptureFixture[str]) -> None:
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "path": "/boom",
            "query_string": b"",
            "headers": [],
            "server": ("test", 80),
            "client": ("test", 80),
        }
    )
    try:
        raise RuntimeError("password=sekret")
    except RuntimeError as exc:
        response = await unhandled_exception(request, exc)
    assert response.status_code == 500
    assert response.body == b'{"detail":"Internal server error"}'
    assert "sekret" not in capsys.readouterr().err


def test_celery_failure_omits_kwargs(caplog: pytest.LogCaptureFixture) -> None:
    assert celery_app.conf.worker_hijack_root_logger is False
    with caplog.at_level(logging.ERROR):
        log_task_failure(
            sender=SimpleNamespace(name="tasks.ingest"),
            task_id="abc",
            kwargs={"password": "sekret"},  # pragma: allowlist secret
        )
    assert "sekret" not in caplog.text
    assert "tasks.ingest" in caplog.text
    assert "abc" in caplog.text
