"""Real end-to-end tests: OpenAI SDK -> API -> Playwright -> chatgpt.com -> API.

They open a browser window and talk to ChatGPT, so they are skipped by default.
Run with:  uv run pytest -m e2e
(While a dev server holds the default profile, add BROWSER_USER_DATA_DIR=<other dir>.)
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor

import openai
import pytest
from fastapi.testclient import TestClient

from app.main import create_app

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def live_client():
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture(scope="module")
def sdk(live_client):
    return openai.OpenAI(
        base_url="http://testserver/v1", api_key="x", http_client=live_client, max_retries=0
    )


def _stream_text(sdk, messages) -> tuple[str, int]:
    chunks = list(sdk.chat.completions.create(model="chatgpt-web", messages=messages, stream=True))
    pieces = [
        c.choices[0].delta.content for c in chunks if c.choices and c.choices[0].delta.content
    ]
    return "".join(pieces), len(pieces)


def test_non_stream_exact_reply(sdk):
    result = sdk.chat.completions.create(
        model="chatgpt-web",
        messages=[
            {
                "role": "user",
                "content": "Reply with exactly this token and nothing else: ZEBRA-7731",
            }
        ],
    )
    answer = result.choices[0].message.content
    assert "ZEBRA-7731" in answer
    assert "Reply with exactly" not in answer  # the reply only, not the prompt


def test_long_streamed_reply_is_complete(sdk):
    text, pieces = _stream_text(
        sdk,
        [
            {
                "role": "user",
                "content": "List the numbers 1 to 30, one per line, each followed by its square, "
                "formatted like '7 -> 49'. After the last line write END-OF-LIST.",
            }
        ],
    )
    assert "30 -> 900" in text and "END-OF-LIST" in text
    assert pieces > 1


def test_code_reply_with_system_prompt(sdk):
    text, _ = _stream_text(
        sdk,
        [
            {"role": "system", "content": "You are a coding assistant. Answer with code only."},
            {
                "role": "user",
                "content": "Write a Python function double(x) in one fenced python code block.",
            },
        ],
    )
    assert "```" in text and "def double" in text
    assert "# Instructions" not in text  # prompt scaffolding not echoed


def test_session_keeps_context_across_turns(sdk, live_client):
    # The fact is only in turn 1. Turn 2 is sent alone into the same ChatGPT chat, so a
    # correct answer proves the session (not prompt flattening) carried the context.
    messages = [
        {"role": "user", "content": "Remember: my project codename is HERON-5521. Reply only: ok"}
    ]
    first, _ = _stream_text(sdk, messages)
    messages += [
        {"role": "assistant", "content": first},
        {"role": "user", "content": "What is my project codename? Reply with the codename only."},
    ]
    store = live_client.app.state.conversation_store
    assert store.get([("user", messages[0]["content"]), ("assistant", first)]) is not None
    second, _ = _stream_text(sdk, messages)
    assert "HERON-5521" in second


def test_parallel_conversations(sdk):
    # Two different conversations run at the same time, each in its own tab.
    def ask(question: str) -> str:
        result = sdk.chat.completions.create(
            model="chatgpt-web", messages=[{"role": "user", "content": question}]
        )
        return result.choices[0].message.content

    with ThreadPoolExecutor(max_workers=2) as pool:
        started = time.monotonic()
        france, japan = pool.map(
            ask, ["Capital of France? One word.", "Capital of Japan? One word."]
        )
        elapsed = time.monotonic() - started
    assert "Paris" in france and "Tokyo" in japan
    print(f"two parallel conversations took {elapsed:.1f}s")


# --- Agent mode: tool calling loop like Continue ---

AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Use this tool if you need to view the contents of an existing file.",
            "parameters": {
                "type": "object",
                "required": ["filepath"],
                "properties": {"filepath": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_existing_file",
            "description": "Use this tool to edit an existing file. If you don't know the "
            "contents of the file, read it first.",
            "parameters": {
                "type": "object",
                "required": ["filepath", "changes"],
                "properties": {"filepath": {"type": "string"}, "changes": {"type": "string"}},
            },
        },
    },
]


def test_agent_reads_then_edits_file_in_one_chat(sdk, live_client):
    files = {"index.html": "<html>\n<body>\n  <h1>Welcome</h1>\n</body>\n</html>\n"}
    tabs_before = set(live_client.app.state.llm_client._tabs)
    messages = [{"role": "user", "content": "In index.html, change the h1 text to: Hello Login"}]
    used: list[str] = []
    last_text = None

    for _ in range(5):
        choice = sdk.chat.completions.create(
            model="chatgpt-web", messages=messages, tools=AGENT_TOOLS
        ).choices[0]
        calls = choice.message.tool_calls or []
        if not calls:
            last_text = choice.message.content
            break
        assert choice.finish_reason == "tool_calls"
        messages.append(
            {
                "role": "assistant",
                "content": choice.message.content,
                "tool_calls": [c.model_dump() for c in calls],
            }
        )
        for call in calls:
            args = json.loads(call.function.arguments)
            used.append(call.function.name)
            if call.function.name == "read_file":
                result = files.get(args["filepath"], "File not found")
            else:
                files[args["filepath"]] = args["changes"]
                result = "File edited successfully."
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})

    assert "read_file" in used and "edit_existing_file" in used, (used, last_text)
    assert "Hello Login" in files["index.html"]
    # The whole loop ran in one ChatGPT chat (one new tab), not a new chat per step.
    assert len(set(live_client.app.state.llm_client._tabs) - tabs_before) == 1
