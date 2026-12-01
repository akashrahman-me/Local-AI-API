# LocalAIAPI

FastAPI service with a layered layout so new features slot in without reshuffling.

## Run

```bash
uv sync
uv run fastapi dev app/main.py
```

- Docs: http://127.0.0.1:8000/docs
- `GET /api/v1/hello` returns hello world
- `POST /api/v1/chat` with `{"prompt": "..."}` returns `{"answer": "...", "provider": "chatgpt-web"}`

```bash
curl -X POST localhost:8000/api/v1/chat -H 'content-type: application/json' \
  -d '{"prompt": "What is FastAPI?"}'
```

The first chat request opens a Chrome window (a separate profile in `.browser-data/`) on chatgpt.com. That window works logged out. To use your account, log in once in that window; the login is kept for later runs. Leave the window open while the server runs.

## Test & lint

```bash
uv run pytest            # unit tests
uv run pytest -m e2e     # end-to-end against real chatgpt.com (opens Chrome)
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
  clients/              # LLM providers behind the LLMClient protocol (chatgpt_web = Playwright)
tests/
```

### Adding a feature

1. `schemas/<feature>.py` – request/response models
2. `services/<feature>_service.py` – logic + a `get_<feature>_service()` provider
3. `api/v1/endpoints/<feature>.py` – router calling the service
4. Register it in `api/v1/router.py`

Note: automating the ChatGPT website may conflict with OpenAI's terms and breaks when their UI changes. For anything beyond personal use, add an official-API client behind the same `LLMClient` interface.

Later layers (e.g. `repositories/`, `db/`, `core/logging.py`) go alongside these when needed. A breaking API change goes in `api/v2/`.
