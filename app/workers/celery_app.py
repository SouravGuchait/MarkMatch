"""Celery application. Importing this module does not connect to the broker."""

from __future__ import annotations

import logging

from celery import Celery
from celery.signals import setup_logging, task_failure, task_retry

from app.core.config import Settings
from app.core.logging import configure_logging

_logger = logging.getLogger("markmatch.worker")
_settings = Settings()

celery_app = Celery("markmatch", broker=_settings.amqp_url)
celery_app.conf.worker_hijack_root_logger = False


def _task_label(sender: object, task_id: str) -> tuple[str, str]:
    name = getattr(sender, "name", "")
    task_name = name if isinstance(name, str) and name else "celery"
    return task_name, task_id


@setup_logging.connect
def configure_worker_logging(**_kwargs: object) -> None:
    """Replace Celery's logging setup with the process dictConfig."""
    configure_logging()


@task_failure.connect
def log_task_failure(sender: object, task_id: str, **_kwargs: object) -> None:
    """Record a failed task without its arguments or exception payload."""
    task_name, logged_id = _task_label(sender, task_id)
    _logger.error("celery task failed name=%s id=%s", task_name, logged_id)


@task_retry.connect
def log_task_retry(sender: object, request: object, **_kwargs: object) -> None:
    """Record a retried task without the retry reason or arguments."""
    request_id = getattr(request, "id", "")
    task_id = request_id if isinstance(request_id, str) else ""
    task_name, logged_id = _task_label(sender, task_id)
    _logger.warning("celery task retry name=%s id=%s", task_name, logged_id)
