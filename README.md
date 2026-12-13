# MarkMatch

MarkMatch, an AI-powered financial trade reconciliation and investigation system.

This project combines three engineering disciplines:
1. Backend engineering: FastAPI, MySQL, Redis, Celery, Docker.
2. AI engineering: RAG, embeddings, vector search, LLM structured outputs, LangGraph.
3. AI infrastructure and security: MCP, human-in-the-loop, guardrails, audit logs, evaluation.
The architecture is deliberately designed so that AI doesn't have unrestricted control over financial data or business decisions.

## From scratch

These are the commands you type. The `apt-get`, `COPY`, and `uv sync` lines in a build log are Docker running the `Dockerfile`. You do not type those yourself.

1. Install [Docker](https://docs.docker.com/get-docker/) and [uv](https://docs.astral.sh/uv/). Python 3.12 is installed by uv.

2. Clone the repo and enter it:

```bash
git clone <your-remote-url> MarkMatch
cd MarkMatch
```

3. Create the local Python environment and the Git hooks:

```bash
uv sync --dev
uv run pre-commit install
```

4. Store secrets only in `your_desired_path/.env`. Do not create a project-local `.env` file. If something else is already using host port 15672, set `RABBITMQ_MANAGEMENT_PORT=15673` in that external file.

5. Build the images, then start the stack. `mm_build` is what prints the Dockerfile steps (`apt-get install default-mysql-client`, copy `app` and `alembic`, `uv sync --frozen --no-dev`). `mm_up` starts MySQL, Redis, RabbitMQ, runs migrations, and starts the API.

```bash
source scripts/compose.sh
mm_build
mm_up
```

Without sourcing the helper, the same two steps are:

```bash
docker compose --env-file your_desired_path/.env build
docker compose --env-file your_desired_path/.env up -d --wait
```

6. Check that it is serving:

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready
```

`/health` only checks that the process is up. `/ready` also checks MySQL, Redis, and RabbitMQ. Pinecone stays `skipped` because the API container is not given a Pinecone key.

Stop the stack with `mm_down`. `mm_down -v` also deletes the MySQL volume, so the next `mm_up` creates the database users again. Compose MySQL is not published on the host and does not replace a MySQL server on port 3307.

## Development setup

Python code lives in the top-level `app` package. The `markmatch` command calls `app.cli:main`. The Massive FX downloader reads `MASSIVE_API_KEY` from the external env file when the variable is not already exported.

The pre-commit hooks run Ruff, Black, isort, BasedPyright, a secret scanner, and a check that market downloads are not staged. To run them manually across the repository:

```bash
uv run pre-commit run --all-files
```

Policy documents are authored under `data/policies/src/` and rendered into `data/policies/`, which is the directory ingestion reads. After changing policy text or `config/policy_parameters.yaml`, run `uv run python scripts/render_policies.py` and verify the committed output with `uv run python scripts/render_policies.py --check`.

Break detection and Gate 2 use the validated Decimal thresholds in `config/policy_parameters.yaml`. Verify detector behavior and policy threshold consistency with `uv run pytest tests/test_detection.py tests/test_loaders.py tests/test_policies.py`.
```bash
uv run python data/market/fetch_massive_fx.py --from 2026-02-27 --to 2026-03-06 --weekend-policy drop
```

## Synthetic dataset

Trades, counterparties, account references, statements, fixings, valuations, and breaks are synthetic. The default FX anchors are the committed synthetic fixture; `WMR_1600` and `ECB_1415` are simulated labels, not real fixing data. The generator combines `GENERATOR_SEED` with the fixture SHA-256, so the same seed and anchor file produce byte-identical CSV and truth files. Its 60 planted breaks across 600 trade/date comparisons are intentionally more frequent than a real portfolio so each investigation path can be demonstrated.

Generate a local fixture-mode dataset offline:

```bash
uv run python data/generate.py --market-data-mode synthetic_fixture --seed 20260101
```

Each run is written to a new UTC timestamped directory under `data/out/runs/`; the existing fixture files remain available as a fallback. File contents remain deterministic for the same seed and anchors. Load the latest completed run with `uv run python scripts/load_data.py`, or select a specific run with `uv run python scripts/load_data.py --out data/out/runs/<timestamp>`.

Massive is optional and local-only. The downloader saves its raw CSV and manifest under the gitignored `data/market/raw/` and `data/market/snapshots/` paths. The generator checks the CSV against its snapshot manifest and refuses to write Massive-derived output inside the repository. No Massive data is included in this repository.
