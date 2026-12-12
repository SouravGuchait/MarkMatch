FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9.17 /uv /uvx /bin/

RUN apt-get update \
    && apt-get install --no-install-recommends -y default-mysql-client \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 markmatch

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY app ./app
COPY ui ./ui
COPY alembic.ini ./alembic.ini
COPY alembic ./alembic
COPY db/post_migrate ./db/post_migrate
COPY scripts/post_migrate.sh ./scripts/post_migrate.sh

RUN uv sync --frozen --no-dev && chown -R markmatch:markmatch /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

USER markmatch
