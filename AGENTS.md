# AGENTS.md

Guide for AI coding agents (Claude Code, Codex, Cursor, etc.) working in this repo.
Read this before changing code. Keep it current when the architecture changes.

## Project

LocalAIAPI: a FastAPI service. It starts as a single hello-world endpoint and will grow into many features, so the layering below is deliberate. Follow it even for small additions.

## Stack

- Python 3.13 (pinned in `.python-version`), managed with **uv**. Use `uv add` / `uv run`, never bare `pip`.
- FastAPI + Pydantic v2 + pydantic-settings
- pytest (+ FastAPI `TestClient`), ruff for lint and format

## Commands

```bash
uv sync                          # install deps
uv run fastapi dev app/main.py   # dev server on :8000, docs at /docs
uv run pytest                    # tests
uv run ruff check . --fix        # lint
uv run ruff format .             # format
```

Before you call a task done, run `uv run pytest` and `uv run ruff check .` and make sure both pass.

## Architecture

```
app/
  main.py                    # create_app() factory, the only place routers are mounted on the app
  core/config.py             # Settings (env / .env); get_settings() is cached
  api/v1/router.py           # aggregates every v1 endpoint router
  api/v1/endpoints/<x>.py    # HTTP layer for one resource
  schemas/<x>.py             # Pydantic request/response models
  services/<x>_service.py    # business logic + get_<x>_service() provider
tests/
  conftest.py                # `client` fixture built from create_app()
  test_<x>.py
```

Request flow: `endpoint -> service (via Depends) -> [repository/client, when added]`.

### Layer rules

1. **Endpoints stay thin.** They parse input, call one service method and return a schema. They hold no business logic and make no direct DB or HTTP calls.
2. **Services own the logic.** Plain classes with no FastAPI imports (except `HTTPException` when unavoidable; prefer domain exceptions). Each service module exposes a `get_<x>_service()` provider that endpoints inject with `Annotated[XService, Depends(get_x_service)]`.
3. **Schemas are the contract.** Every endpoint declares `response_model`. Don't return raw dicts or ORM objects.
4. **Config only through `get_settings()`.** Never call `os.environ` directly. Add new settings as typed fields on `Settings` and document them in `.env.example`.
5. **Dependencies point inward:** `api -> services -> schemas/core`. Services never import from `api`.
6. **Versioning:** new routes go under `api/v1/`. A breaking change gets `api/v2/` and its own router, mounted in `create_app()`.

### Planned or optional layers (add them when first needed, following this shape)

- `app/repositories/` for data access, injected into services the same way services are injected into endpoints
- `app/db/` for engine/session setup and models
- `app/clients/` for outbound HTTP/AI-provider clients
- `app/core/logging.py`, `app/core/exceptions.py` (domain exceptions + handlers registered in `create_app()`)

When you add one of these, update this file's Architecture section.

## Conventions

- Type hints everywhere and ruff-clean. Line length is 100.
- Absolute imports from `app.` (e.g. `from app.services.hello_service import HelloService`).
- File naming: `endpoints/<resource>.py`, `schemas/<resource>.py`, `services/<resource>_service.py`, `tests/test_<resource>.py`.
- Router objects are named `router`, with `prefix="/<resource>"` and `tags=["<resource>"]`.
- Every new endpoint gets at least one test in `tests/`. To replace a service in tests, use `app.dependency_overrides[get_x_service]`.

## Adding a feature

Use the step-by-step in `.claude/skills/add-feature/SKILL.md`. The short version: schema, then service, then endpoint, then register it in `api/v1/router.py`, then add a test.
