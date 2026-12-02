# LocalAIAPI

An OpenAI-compatible API in front of ChatGPT's website, for tools like the Continue VS Code extension. It drives chatgpt.com in Chrome with Playwright and captures the reply from the page's network stream. Built on FastAPI with a layered layout (see [AGENTS.md](AGENTS.md)).

## Run

```bash
uv sync
uv run fastapi dev app/main.py
```

- `GET /v1/models`, `POST /v1/chat/completions` (OpenAI-compatible, streaming supported)
- `GET /api/v1/hello`
- Interactive docs: http://127.0.0.1:8000/docs

```bash
curl localhost:8000/v1/chat/completions -H 'content-type: application/json' \
  -d '{"model": "chatgpt-web", "messages": [{"role": "user", "content": "What is FastAPI?"}]}'
```

### Use with Continue (VS Code)

Add the model from [examples/continue-config.yaml](examples/continue-config.yaml) to `~/.continue/config.yaml`:

```yaml
models:
  - name: ChatGPT (LocalAIAPI)
    provider: openai
    model: chatgpt-web
    apiBase: http://localhost:8000/v1
    apiKey: local
    roles: [chat, edit, apply]
    capabilities: [tool_use]
```

Chat, Edit and **Agent** mode work. In Agent mode ChatGPT reads, creates and edits your files through Continue's tools, all in one ChatGPT chat. `capabilities: [tool_use]` is required, or Continue won't send its tools. Autocomplete isn't supported.

### Use with Nanobrowser (Chrome extension)

In Nanobrowser's settings, add an **OpenAI-compatible** provider with base URL `http://localhost:8000/v1`, any API key, and the model `chatgpt-web`. Then press **Test models**: it reads the model's context window and capabilities from `GET /v1/models`. Without that test, Nanobrowser assumes a 16k window for a local server, compacts its history on almost every question, and each compaction opens a new ChatGPT tab. If you added the model before this change, test it again. The advertised window is `OPENAI_CONTEXT_WINDOW` (default 128000).

The agent's browser tools reach ChatGPT as text commands (like Continue's tools). The model is advertised as text-only, so Nanobrowser sends page outlines and no screenshots.

### Sessions

Each conversation gets its own ChatGPT tab. A follow-up message goes into the same ChatGPT chat, so ChatGPT keeps the real context, and different conversations run in parallel. Up to `CHATGPT_MAX_TABS` (default 5) conversations stay open. Beyond that, or after a server restart, a conversation continues in a new chat that receives the earlier messages as context.

### Browser

The first request opens a Chrome window with a separate profile (`.browser-data/`). Leave it open while the server runs; if you close it, it reopens on the next request. It uses chatgpt.com **logged out**, which is the only mode verified so far.

## Test & lint

```bash
uv run pytest            # unit tests
uv run pytest -m e2e     # end-to-end against real chatgpt.com (opens Chrome)
uv run ruff check .
```

Note: automating the ChatGPT website may conflict with OpenAI's terms and breaks when their site changes. For anything beyond personal use, add an official-API client behind the same `LLMClient` interface.
