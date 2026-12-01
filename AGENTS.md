# AGENTS.md

Guide for AI coding agents (Claude Code, Codex, Cursor, etc.) working in this repo.
Read this before changing code. Keep it current when the architecture changes.

## Project

LocalAIAPI is a FastAPI service that exposes ChatGPT through an **OpenAI-compatible API**, so OpenAI clients such as the Continue VS Code extension can use it. It drives chatgpt.com in a real Chrome browser with Playwright. The page sends each message itself, and the reply is captured from the page's own network stream.

- `GET /v1/models`, `POST /v1/chat/completions` (streaming + non-streaming)
- **Sessions:** a follow-up request continues the same ChatGPT chat and sends only the newest message(s), so ChatGPT keeps real context.
- **Tool calling** (Continue Agent mode): OpenAI `tools` are taught to ChatGPT as a text protocol and returned as real `tool_calls`.
- `GET /api/v1/hello` is the scaffold example endpoint.

The service will grow into many features, so the layering below is deliberate. Follow it even for small additions. **Keep the code clean:** no legacy/compat paths and no unverified alternative implementations. When ChatGPT changes, replace the old handling rather than keeping both.

## Stack

- Python 3.13 (pinned in `.python-version`), managed with **uv**. Use `uv add` / `uv run`, never bare `pip`.
- FastAPI + Pydantic v2 + pydantic-settings
- Playwright (async), driving installed Google Chrome (`channel="chrome"`) with a persistent profile in `.browser-data/` (gitignored)
- pytest (+ FastAPI `TestClient`, official `openai` SDK for compatibility tests), ruff for lint and format

## Commands

```bash
uv sync                          # install deps
uv run fastapi dev app/main.py   # dev server on :8000, docs at /docs
uv run pytest                    # unit tests (fast, no browser)
uv run pytest -m e2e             # real end-to-end tests: opens Chrome and talks to chatgpt.com
uv run ruff check . --fix        # lint
uv run ruff format .             # format
```

Before you call a task done, run `uv run pytest` and `uv run ruff check .` and make sure both pass. If you touched `app/clients/chatgpt_web/`, the session logic or the OpenAI API, also run `uv run pytest -m e2e`. A Chrome profile can only be open in one process, so while a dev server is running use `BROWSER_USER_DATA_DIR=<other dir> uv run pytest -m e2e`.

## Architecture

```
app/
  main.py                        # create_app(llm_client=None); lifespan owns LLM client + ConversationStore
  core/config.py                 # Settings (env / .env); get_settings() is cached
  core/exceptions.py             # AppError hierarchy -> HTTP status + OpenAI-style error body
  core/dependencies.py           # app-wide providers: get_llm_client(), get_conversation_store()
  api/openai/                    # OpenAI-compatible routes, mounted at settings.openai_prefix (/v1)
    endpoints/chat_completions.py
    endpoints/models.py
  api/v1/                        # own (non-OpenAI) API, mounted at settings.api_v1_prefix
  schemas/openai.py              # OpenAI request/response/chunk models
  schemas/<x>.py                 # other request/response models
  services/completion_service.py # chat completions + SSE + session resume/new-chat + tool_calls output
  services/tool_calls.py         # tool protocol: prompt section, ```tool_call parsing, stream splitter
  services/conversation_store.py # history hash -> Conversation (LRU + TTL, in memory)
  services/prompt_builder.py     # messages -> turns; turns -> one prompt for a new chat
  services/<x>_service.py        # business logic + get_<x>_service() provider
  clients/base.py                # LLMClient Protocol + Conversation dataclass
  clients/factory.py             # build_llm_client(settings) picks the provider
  clients/chatgpt_web/           # Playwright client for chatgpt.com
    client.py                    #   one tab per conversation, per-tab lock, LRU tab eviction
    capture_hook.js              #   init script: wraps window.fetch, forwards reply-stream chunks
    stream_parser.py             #   reply stream (NDJSON) -> text deltas
    selectors.py                 #   stream URL pattern + composer selector, so fix site changes here
tests/
  conftest.py                    # FakeLLMClient (resumable fake chats) + `client` fixture
  fixtures/                      # real, sanitized ChatGPT stream captures
  test_e2e_chatgpt.py            # @pytest.mark.e2e, real browser
```

Request flow: `endpoint -> service (via Depends) -> LLMClient (app.state, via get_llm_client)`.

### Layer rules

1. **Endpoints stay thin.** They parse input, call one service method and return a schema. They hold no business logic and make no direct DB or HTTP calls.
2. **Services own the logic.** Service classes are plain Python with no FastAPI usage; only the module's provider function may use `Depends`. Each service module exposes a `get_<x>_service()` provider that endpoints inject with `Annotated[XService, Depends(get_x_service)]`.
3. **Schemas are the contract.** Every endpoint declares `response_model`. Don't return raw dicts or ORM objects.
4. **Config only through `get_settings()`.** Never call `os.environ` directly. Add new settings as typed fields on `Settings` and document them in `.env.example`.
5. **Dependencies point inward:** `api -> services -> clients/schemas/core`. Services never import from `api`, and services depend on the `LLMClient` protocol, never a concrete client.
6. **Versioning:** own routes go under `api/v1/`. A breaking change gets `api/v2/` and its own router, mounted in `create_app()`.
7. **Errors:** raise an `AppError` subclass from `core/exceptions.py`: `InvalidRequestError` 400, `ConversationNotFoundError` 404, `LLMClientError` 502, `LLMUnavailableError` 503, `LLMTimeoutError` 504. Don't raise `HTTPException` from clients or services.

### Planned or optional layers (add them when first needed, following this shape)

- `app/repositories/` + `app/db/` for persistence (e.g. a persistent ConversationStore)
- More providers in `app/clients/<provider>/`: implement `LLMClient` and select it in `clients/factory.py`
- `app/core/logging.py` for structured logging

When you add one of these, update this file's Architecture section.

## Sessions (conversation continuity)

OpenAI clients are stateless: every request carries the whole `messages` history.

1. `prompt_builder.to_turns()` normalizes messages to `(role, text)` turns. Assistant tool calls are rendered as canonical ```tool_call blocks and tool results as "`name` returned: ...", so agent exchanges hash and replay consistently.
2. The turns are split at the **last assistant turn**. `ConversationStore.get(earlier)` looks up the history up to that turn. The newer turns (user and/or tool results) are what's new.
   - **Hit:** `client.stream(build_follow_up(new_turns), conversation)` sends only the new message(s) into the same ChatGPT chat.
   - **Miss** (first message, unknown or edited history, restart, expired): `client.stream(build_prompt(all_turns), Conversation())` starts a new chat with system prompt + history + current message in one prompt.
   - If the chat is gone (`ConversationNotFoundError`, e.g. its tab was evicted), it does the same as a miss.
3. After a **successful** reply: `conversation.version += 1` and `store.put(turns + [("assistant", assistant_text(content, calls))], conversation)`.
4. When the request has tools, a `("tools", sha256(tools section))` marker turn is prepended to every key. Different tools means a different chat, because the tool list lives in the chat's first prompt.

The version check stops a "regenerate"/retry of an older turn from continuing a chat that has already moved on. Keys hash the turns with whitespace normalized. The store is in memory (LRU `conversation_store_size`, TTL `conversation_ttl_seconds`), so a restart just means the next request starts a new chat with its history.

## ChatGPT web client

- **Tabs:** each `Conversation.ref` is a tab id. A new conversation opens a new tab on `chatgpt_url`, and follow-ups type into that tab. Logged-out chats can't be reopened by URL (it redirects home), so the tab *is* the session. At most `chatgpt_max_tabs` tabs stay open: the least recently used idle tab is closed when room is needed, and `LLMUnavailableError` is raised if all are busy. Requests without a conversation use a temporary tab that is closed afterwards.
- **Concurrency:** one `asyncio.Lock` per tab (held for the whole stream), so different conversations run in parallel. `_browser_lock` only guards launch, tab creation and eviction.
- **Capture:** `capture_hook.js` is a context init script. It wraps `window.fetch`, and for POSTs matching `selectors.STREAM_URL_PATTERN` it reads `response.clone()` and sends chunks to Python through `context.expose_binding("__localaiCapture")`. Events are routed to the tab by `source["page"]`. The page is otherwise untouched. **Never** call ChatGPT's backend directly, forge sentinel/proof-of-work/Turnstile tokens, or add code that bypasses CAPTCHAs or bot detection.
- **Wire format** (`stream_parser.py`): `POST /unauth-mweb/conversation/updates` returns NDJSON. Each `content` event carries the full reply so far in `dil.fallbackMarkdown`, and `{"type":"end"}` ends the stream. The tail of a snapshot can be rewritten (e.g. a code fence shown closed early), so the parser emits only text that two consecutive snapshots agree on, then flushes the rest in `finish()`. It also collapses the extra blank lines between blocks, outside code fences only.
- **Failure modes:** composer not visible, or no stream within `chatgpt_stream_start_timeout` -> `LLMUnavailableError` (503; usually the window needs attention, or ChatGPT changed). Reply not finished within `chatgpt_response_timeout` -> `LLMTimeoutError` (504). Browser window closed by the user -> relaunched on the next request.
- **Scope:** verified against chatgpt.com **logged out** only. The logged-in page uses different markup and a different network API. Supporting it means verifying it live first, then replacing or extending `selectors.py` / `stream_parser.py` with tests.
- **When capture breaks:** run `uv run pytest -m e2e`. Log the POSTs made after sending (URL, content type, body) to find the new endpoint/format, then update `selectors.py` / `stream_parser.py`. Replace the fixture with a new sanitized capture (strip tokens/ids), update the parser tests, and re-run e2e.

## Tool calling (Continue Agent mode)

ChatGPT's web chat has no function-calling API, so tools are emulated in text (`services/tool_calls.py`):

- **Prompt:** when `request.active_tools()` is non-empty (`tools` given and `tool_choice != "none"`), the first prompt of a chat gets a "Working with the user's files" section. It lists each tool (name, description, JSON schema), shows an example call, and tells ChatGPT to write
  ```` ```tool_call ```` blocks with `{"name": ..., "arguments": {...}}`. **Frame them as commands the editor runs from plain text.** When told about "tools", ChatGPT assumes its own built-in tools and refuses ("I can't access the workspace tools"); this was verified live. Follow-ups in a tool chat end with `FOLLOW_UP_REMINDER`.
- **Parsing:** code fences reach us verbatim, so blocks are matched with the closing fence at line start (fences inside JSON strings are safe). A block becomes a `ToolCall` only if it is a JSON object that calls a listed tool.
- **Repair:** long blocks (e.g. a whole HTML file in `edit_existing_file`) often have small JSON slips. `_load_json` accepts raw newlines inside strings (`strict=False`) and appends missing closing braces/brackets (seen live: `..."}` instead of `..."}}`). It never guesses an unterminated string.
- **Correction:** blocks that still fail (`ParsedToolCalls.invalid`, with the error) trigger one follow-up in the same chat, `correction_prompt()`, asking the model to resend them. If it resends valid calls, they replace the invalid blocks. Otherwise the blocks stay visible as text and `finish_reason` is `stop`. This happens before any tool call is emitted, in both the streaming and non-streaming paths.
- **Streaming:** `ToolCallSplitter` streams normal text immediately and holds back a trailing partial line that could become the marker. From the first marker on, it buffers. At the end (after any correction) it emits the leftover text, then one `delta.tool_calls` chunk, then `finish_reason="tool_calls"`.
- **Debugging a failing agent step:** reproduce it through the API with the same prompt and Continue's tool names (see `test_agent_reads_then_edits_file_in_one_chat`), and watch the server log for `Invalid tool_call block (...)` warnings. ChatGPT's replies vary between runs, so e2e agent tests can occasionally fail on a reply that skips the tools; rerun before assuming a regression.
- **Response:** `content` (or null) + `tool_calls` with ids `call_<hex>`, arguments as a JSON string.
- Continue only sends tools to models it believes support them, so the model config needs `capabilities: [tool_use]` (see `examples/continue-config.yaml`).

## OpenAI compatibility rules

- Accept and ignore unknown request fields (`extra="allow"`). Clients send temperature, max_tokens, tools, etc.
- Echo the request `model` back in responses.
- Streaming: first chunk `delta.role="assistant"`, content chunks, a final chunk with `finish_reason="stop"`, an optional usage chunk (`stream_options.include_usage`), then `data: [DONE]`. All chunks share one `id`.
- Errors use the OpenAI shape `{"error": {"message", "type", "code"}}` (`AppError.to_payload()`). Before streaming starts they are real HTTP errors, because the service awaits the first delta before returning the `StreamingResponse`. After that they are sent in-band as a `data: {"error": ...}` event followed by `[DONE]`.
- Tool calls: supported via the text protocol above (`tools`, `tool_choice` auto/none/required/named, `tool` result messages).
- Not supported: images, `/v1/completions` (FIM/autocomplete), token usage counts (always 0).
- `tests/test_openai_api.py` checks all of this through the official `openai` SDK. Keep it passing.

## Conventions

- Type hints everywhere and ruff-clean. Line length is 100.
- Absolute imports from `app.` (e.g. `from app.services.hello_service import HelloService`).
- File naming: `endpoints/<resource>.py`, `schemas/<resource>.py`, `services/<resource>_service.py`, `tests/test_<resource>.py`.
- Router objects are named `router`, with `prefix="/<resource>"` and `tags=["<resource>"]`.
- Every new endpoint gets at least one test in `tests/`. Unit tests never launch a browser: use `create_app(llm_client=FakeLLMClient())` (the `client` fixture) or `app.dependency_overrides`.

## Adding a feature

Use the step-by-step in `.claude/skills/add-feature/SKILL.md`. The short version: schema, then service, then endpoint, then register it in `api/v1/router.py`, then add a test.
