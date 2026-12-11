# MarkMatch

MarkMatch, an AI-powered financial trade reconciliation and investigation system.

This project combines three engineering disciplines:
1. Backend engineering: FastAPI, MySQL, Redis, Celery, Docker.
2. AI engineering: RAG, embeddings, vector search, LLM structured outputs, LangGraph.
3. AI infrastructure and security: MCP, human-in-the-loop, guardrails, audit logs, evaluation.
The architecture is deliberately designed so that AI doesn't have unrestricted control over financial data or business decisions.

## Development setup

Install the development tools and enable the Git checks:

```bash
uv sync --dev
uv run pre-commit install
```

Python code lives in the top-level `app` package. The `markmatch` command calls `app.cli:main`.

Secrets load from `~/.config/env_vars/mark_match/.env`, outside this repository. `.env.example` lists the variable names with placeholders. The Massive FX downloader reads `MASSIVE_API_KEY` from that file when the variable is not already exported. Local MySQL is the existing server on port 3307. This repository does not start a database.

The pre-commit hooks run Ruff, Black, isort, basedpyright, a secret scanner, and a check that market downloads are not staged. To run them manually across the repository:

```bash
uv run pre-commit run --all-files
```
```bash
uv run python data/market/fetch_massive_fx.py --from 2026-02-27 --to 2026-03-06 --weekend-policy drop
```