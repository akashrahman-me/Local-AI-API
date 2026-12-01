# LocalAIAPI

FastAPI service with a layered layout so new features slot in without reshuffling.

## Run

```bash
uv sync
uv run fastapi dev app/main.py
```

- Endpoint: http://127.0.0.1:8000/api/v1/hello
- Docs: http://127.0.0.1:8000/docs

## Test & lint

```bash
uv run pytest
uv run ruff check .
```

## Layout

```
app/
  main.py               # create_app() factory: wires settings + routers
  core/config.py        # Settings (env / .env via pydantic-settings)
  api/v1/router.py      # aggregates v1 endpoint routers
  api/v1/endpoints/     # one module per resource; thin HTTP layer
  schemas/              # Pydantic request/response models
  services/             # business logic, injected via Depends()
tests/
```

### Adding a feature

1. `schemas/<feature>.py` – request/response models
2. `services/<feature>_service.py` – logic + a `get_<feature>_service()` provider
3. `api/v1/endpoints/<feature>.py` – router calling the service
4. Register it in `api/v1/router.py`

Later layers (e.g. `repositories/`, `db/`, `core/logging.py`) go alongside these when needed. A breaking API change goes in `api/v2/`.
