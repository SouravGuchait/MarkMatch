"""JSON logging via dictConfig, with request context and secret redaction."""

from __future__ import annotations

import json
import logging
import logging.config
import re
import sys
from collections.abc import Mapping
from contextvars import ContextVar
from types import TracebackType

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
investigation_id_var: ContextVar[str] = ContextVar("investigation_id", default="-")

_HANDLER = "markmatch_stderr"
_REDACTED = "[REDACTED]"
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(\bauthorization\s*[:=]\s*bearer\s+)\S+"),
    re.compile(r"(?i)(\bbearer\s+)\S+"),
    re.compile(r"(?i)(\b(?:password|passwd|token|api[_-]?key|secret)\s*[:=]\s*)\S+"),
    re.compile(r"(?i)(\baccount(?:_ref|_reference)?\s*[:=]\s*)\S+"),
    re.compile(r"(?i)https?://\S*reset\S*"),
)


def redact_text(text: str) -> str:
    """Replace secret-shaped fragments and leave the rest of the line intact."""
    redacted = text
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(_redact_match, redacted)
    return redacted


def _redact_match(match: re.Match[str]) -> str:
    if match.lastindex:
        return match.group(1) + _REDACTED
    return _REDACTED


class ContextFilter(logging.Filter):
    """Attach the current request and investigation ids to each record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.__dict__["request_id"] = request_id_var.get()
        record.__dict__["investigation_id"] = investigation_id_var.get()
        return True


class RedactFilter(logging.Filter):
    """Redact secrets on the formatted message before it reaches a handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_text(record.getMessage())
        record.args = ()
        if record.exc_text is not None:
            record.exc_text = redact_text(record.exc_text)
        return True


class JsonFormatter(logging.Formatter):
    """Emit one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        request_id = _record_str(record.__dict__, "request_id")
        investigation_id = _record_str(record.__dict__, "investigation_id")
        payload: dict[str, str] = {
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
            "request_id": request_id,
            "investigation_id": investigation_id,
        }
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload)


def _record_str(values: Mapping[str, object], key: str) -> str:
    value = values.get(key, "-")
    if isinstance(value, str) and value:
        return value
    return "-"


def _logging_config() -> Mapping[str, object]:
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {
            "context": {"()": ContextFilter},
            "redact": {"()": RedactFilter},
        },
        "formatters": {"json": {"()": JsonFormatter}},
        "handlers": {
            _HANDLER: {
                "class": "logging.StreamHandler",
                "formatter": "json",
                "filters": ["context", "redact"],
                "stream": "ext://sys.stderr",
            }
        },
        "root": {"level": "INFO", "handlers": [_HANDLER]},
    }


def configure_logging() -> None:
    """Install the process log configuration. A second call replaces the same handler."""
    root = logging.getLogger()
    root.handlers = [handler for handler in root.handlers if handler.name != _HANDLER]
    logging.config.dictConfig(dict(_logging_config()))
    sys.excepthook = _excepthook


def _excepthook(
    exc_type: type[BaseException],
    exc: BaseException,
    tb: TracebackType | None,
) -> None:
    logging.getLogger("markmatch").critical("unhandled exception", exc_info=(exc_type, exc, tb))
