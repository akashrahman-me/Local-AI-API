# AGENTS.md

Guide for AI coding agents (Claude Code, Codex, Cursor, etc.) working in this repo.
Read this before changing code. Keep it current when the architecture changes.

## Project

LocalAIAPI: a FastAPI service that exposes an LLM over a local HTTP API. Right now `POST /api/v1/chat` sends the prompt to chatgpt.com by driving a real Chrome browser with Playwright and returns the captured reply. The service will grow into many features, so the layering below is deliberate. Follow it even for small additions.

## Stack

- Python 3.13 (pinned in `.python-version`), managed with **uv**. Use `uv add` / `uv run`, never bare `pip`.
- FastAPI + Pydantic v2 + pydantic-settings
- Playwright (async), driving installed Google Chrome (`channel="chrome"`) with a persistent profile in `.browser-data/` (gitignored, holds login cookies)
- pytest (+ FastAPI `TestClient`), ruff for lint and format

## Commands

```bash
uv sync                          # install deps
uv run fastapi dev app/main.py   # dev server on :8000, docs at /docs
uv run pytest                    # unit tests (fast, no browser)
uv run pytest -m e2e             # real end-to-end tests: opens Chrome and talks to chatgpt.com
uv run ruff check . --fix        # lint
uv run ruff format .             # format
```

Before you call a task done, run `uv run pytest` and `uv run ruff check .` and make sure both pass. If you touched `app/clients/chatgpt_web/`, also run `uv run pytest -m e2e`.

## Architecture

```
app/
  main.py                    # create_app(llm_client=None) factory; lifespan owns the LLM client
  core/config.py             # Settings (env / .env); get_settings() is cached
  core/exceptions.py         # AppError hierarchy -> HTTP status, handlers registered in create_app()
  core/dependencies.py       # app-wide providers, e.g. get_llm_client() from app.state
  clients/base.py            # LLMClient Protocol (name, ask(), close()), which services depend on
  clients/factory.py         # build_llm_client(settings) picks the provider
  clients/chatgpt_web/       # Playwright client for chatgpt.com
    client.py                #   lazy browser start, one page, asyncio.Lock, new chat per request
    selectors.py             #   ALL chatgpt.com DOM selectors, so fix UI changes here
  api/v1/router.py           # aggregates every v1 endpoint router
  api/v1/endpoints/<x>.py    # HTTP layer for one resource
  schemas/<x>.py             # Pydantic request/response models
  services/<x>_service.py    # business logic + get_<x>_service() provider
tests/
  conftest.py                # `client` fixture built from create_app()
  test_<x>.py
```

Request flow: `endpoint -> service (via Depends) -> LLMClient (app.state, via get_llm_client)`.

### Layer rules

1. **Endpoints stay thin.** They parse input, call one service method and return a schema. They hold no business logic and make no direct DB or HTTP calls.
2. **Services own the logic.** Service classes are plain Python with no FastAPI usage; only the module's provider function may use `Depends`. Each service module exposes a `get_<x>_service()` provider that endpoints inject with `Annotated[XService, Depends(get_x_service)]`.
3. **Schemas are the contract.** Every endpoint declares `response_model`. Don't return raw dicts or ORM objects.
4. **Config only through `get_settings()`.** Never call `os.environ` directly. Add new settings as typed fields on `Settings` and document them in `.env.example`.
5. **Dependencies point inward:** `api -> services -> clients/schemas/core`. Services never import from `api`, and services depend on the `LLMClient` protocol, never a concrete client.
6. **Versioning:** new routes go under `api/v1/`. A breaking change gets `api/v2/` and its own router, mounted in `create_app()`.
7. **Errors:** raise an `AppError` subclass from `core/exceptions.py` (e.g. `LLMUnavailableError` -> 503, `LLMTimeoutError` -> 504, `LLMClientError` -> 502). Don't raise `HTTPException` from clients or services.

### Planned or optional layers (add them when first needed, following this shape)

- `app/repositories/` for data access, injected into services the same way services are injected into endpoints
- `app/db/` for engine/session setup and models
- More providers in `app/clients/<provider>/`: implement `LLMClient` and select it in `clients/factory.py`
- `app/core/logging.py` for structured logging

When you add one of these, update this file's Architecture section.

## ChatGPT web client notes

- **Capture logic:** count assistant messages, send the prompt, wait for a new assistant message, then return once it has the `data-message-complete` attribute. If that marker never appears, it falls back to returning once the text has been unchanged for 3s. Text comes from `[data-assistant-markdown-root]`.
- **When capture breaks** (ChatGPT changed its UI): run `uv run pytest -m e2e`, inspect the DOM, update `selectors.py` only, and re-run e2e.
- **Ready check:** a composer missing after load raises `LLMUnavailableError` (503). Usually the browser window needs a login or a human-verification step. Never add code that bypasses CAPTCHAs or bot detection.
- **Concurrency:** requests are serialised through one page. To scale, use a pool of pages/contexts behind the same `LLMClient` interface.
- **Unit tests** never launch a browser: they pass a fake via `create_app(llm_client=FakeLLMClient())` (see `tests/conftest.py`).

## Conventions

- Type hints everywhere and ruff-clean. Line length is 100.
- Absolute imports from `app.` (e.g. `from app.services.hello_service import HelloService`).
- File naming: `endpoints/<resource>.py`, `schemas/<resource>.py`, `services/<resource>_service.py`, `tests/test_<resource>.py`.
- Router objects are named `router`, with `prefix="/<resource>"` and `tags=["<resource>"]`.
- Every new endpoint gets at least one test in `tests/`. To replace a service in tests, use `app.dependency_overrides[get_x_service]`.

## Adding a feature

Use the step-by-step in `.claude/skills/add-feature/SKILL.md`. The short version: schema, then service, then endpoint, then register it in `api/v1/router.py`, then add a test.
