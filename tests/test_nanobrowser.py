"""Nanobrowser (Chrome extension) through its OpenAI-compatible provider.

`fixtures/nanobrowser_requests.json` holds the request bodies that Nanobrowser's AI SDK
(`ai` 7.0.150, `@ai-sdk/openai` 4.0.101) sends for two questions in one conversation: a
snapshot step, a `done` step, then a second question answered with `done`. Each step adds
a <browser-state> user message, and messages of one role are merged into content parts.
"""

import json
from pathlib import Path

import pytest

from app.services.tool_calls import render_call

FIXTURE = Path(__file__).parent / "fixtures" / "nanobrowser_requests.json"
REQUESTS = json.loads(FIXTURE.read_text())


def _reply(body: dict, index: int) -> str:
    """The reply the fake model gives to request `index`: the assistant turn the next request
    carries (the last request's reply is a final `done`)."""
    if index + 1 < len(REQUESTS):
        assistant = [m for m in REQUESTS[index + 1]["messages"] if m["role"] == "assistant"][-1]
        text, calls = assistant["content"] or "", assistant["tool_calls"]
    else:
        text, calls = "", [{"function": {"name": "done", "arguments": '{"outcome": "success"}'}}]
    blocks = [
        render_call(c["function"]["name"], json.loads(c["function"]["arguments"])) for c in calls
    ]
    return "\n\n".join([text, *blocks]).strip()


def _tool_calls(response) -> list[dict]:
    calls: list[dict] = []
    for line in response.text.splitlines():
        if line.startswith("data: {"):
            for choice in json.loads(line[6:])["choices"]:
                calls += choice["delta"].get("tool_calls") or []
    return calls


@pytest.mark.parametrize("index", range(len(REQUESTS)))
def test_captured_request_is_accepted(client, fake_llm, index):
    fake_llm.chunks = [_reply(REQUESTS[index], index)]
    response = client.post("/v1/chat/completions", json=REQUESTS[index])
    assert response.status_code == 200
    assert response.text.rstrip().endswith("data: [DONE]")
    assert _tool_calls(response), "every scripted step answers with a tool call"


def test_whole_session_stays_in_one_chat(client, fake_llm):
    for index, body in enumerate(REQUESTS):
        fake_llm.chunks = [_reply(body, index)]
        response = client.post("/v1/chat/completions", json=body)
        assert response.status_code == 200
        expected = REQUESTS[index + 1]["messages"] if index + 1 < len(REQUESTS) else None
        if expected:
            sent = [m for m in expected if m["role"] == "assistant"][-1]["tool_calls"]
            got = _tool_calls(response)
            assert [c["function"]["name"] for c in got] == [c["function"]["name"] for c in sent]

    refs = [ref for _, ref in fake_llm.calls]
    assert refs == [None, "chat-1", "chat-1"]  # one ChatGPT chat (one tab) for both questions
    first, step, question = fake_llm.prompts
    assert "# Instructions" in first and "### snapshot" in first
    assert "`snapshot` returned:" in step and "<browser-state>" in step
    assert "`done` returned:" in question and "How many links does it have?" in question
