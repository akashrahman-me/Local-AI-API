"""OpenAI compatibility, checked with the official openai SDK (what Continue's
`provider: openai` speaks) plus raw SSE checks."""

import json

import openai
import pytest

from app.core.exceptions import LLMTimeoutError, LLMUnavailableError


@pytest.fixture
def sdk(client):
    return openai.OpenAI(
        base_url="http://testserver/v1", api_key="anything", http_client=client, max_retries=0
    )


def test_models(sdk):
    assert [m.id for m in sdk.models.list().data] == ["chatgpt-web"]


def test_model_card_states_capabilities(client):
    """Nanobrowser reads these; without them it assumes a 16k window for a local server."""
    (card,) = client.get("/v1/models").json()["data"]
    assert card["context_length"] == 128_000
    assert card["input_modalities"] == ["text"]
    assert card["supports_reasoning"] is False


def test_completion_non_stream(sdk, fake_llm):
    result = sdk.chat.completions.create(
        model="chatgpt-web",
        messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
        temperature=0.2,  # unknown params are accepted
        max_tokens=100,
    )
    assert result.choices[0].message.content == "fake answer"
    assert result.choices[0].finish_reason == "stop"
    assert result.model == "chatgpt-web"
    assert fake_llm.calls == [("# Instructions\n\nsys\n\n# Current message (User)\n\nhi", None)]


def test_completion_stream(sdk):
    stream = sdk.chat.completions.create(
        model="my-model",
        messages=[{"role": "user", "content": "hi"}],
        stream=True,
        stream_options={"include_usage": True},
    )
    chunks = list(stream)
    content = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
    assert content == "fake answer"
    assert chunks[0].choices[0].delta.role == "assistant"
    assert [c.choices[0].finish_reason for c in chunks if c.choices][-1] == "stop"
    assert chunks[-1].usage is not None
    assert {c.id for c in chunks} == {chunks[0].id}
    assert all(c.model == "my-model" for c in chunks)


def test_stream_raw_sse_format(client):
    with client.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": "m",
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
        },
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = [line for line in response.iter_lines() if line]
    assert all(e.startswith("data: ") for e in events)
    assert events[-1] == "data: [DONE]"
    assert json.loads(events[0][6:])["object"] == "chat.completion.chunk"


def test_error_before_stream_is_http_error(sdk, fake_llm):
    fake_llm.error, fake_llm.error_after = LLMUnavailableError("log in first"), 0
    with pytest.raises(openai.APIStatusError) as info:
        list(
            sdk.chat.completions.create(
                model="m", messages=[{"role": "user", "content": "x"}], stream=True
            )
        )
    assert info.value.status_code == 503
    assert "log in first" in str(info.value)


def test_error_mid_stream_is_reported_in_band(client, fake_llm):
    fake_llm.error, fake_llm.error_after = LLMTimeoutError("too slow"), 1
    with client.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": "m",
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
        },
    ) as response:
        events = [line for line in response.iter_lines() if line]
    assert response.status_code == 200
    assert json.loads(events[-2][6:])["error"]["message"] == "too slow"
    assert events[-1] == "data: [DONE]"


def test_non_stream_error(sdk, fake_llm):
    fake_llm.error, fake_llm.error_after = LLMTimeoutError("too slow"), 0
    with pytest.raises(openai.APIStatusError) as info:
        sdk.chat.completions.create(model="m", messages=[{"role": "user", "content": "x"}])
    assert info.value.status_code == 504


def test_rejects_request_without_user_turn(sdk):
    with pytest.raises(openai.BadRequestError):
        sdk.chat.completions.create(model="m", messages=[{"role": "system", "content": "x"}])


# --- sessions ---

SYSTEM = {"role": "system", "content": "You are helpful."}


def _ask(sdk, messages, stream):
    if stream:
        chunks = sdk.chat.completions.create(model="m", messages=messages, stream=True)
        return "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
    return sdk.chat.completions.create(model="m", messages=messages).choices[0].message.content


@pytest.mark.parametrize("stream", [False, True])
def test_follow_up_continues_same_chat_with_only_new_message(sdk, fake_llm, stream):
    first = [SYSTEM, {"role": "user", "content": "q1"}]
    answer = _ask(sdk, first, stream)

    second = [*first, {"role": "assistant", "content": answer}, {"role": "user", "content": "q2"}]
    _ask(sdk, second, stream)

    assert fake_llm.calls[0][1] is None  # new chat with the flattened prompt
    assert fake_llm.calls[1] == ("q2", "chat-1")  # same chat, newest message only


def test_three_turns_stay_in_one_chat(sdk, fake_llm):
    messages = [{"role": "user", "content": "q1"}]
    for q in ("q2", "q3"):
        answer = _ask(sdk, messages, stream=True)
        messages += [{"role": "assistant", "content": answer}, {"role": "user", "content": q}]
    _ask(sdk, messages, stream=True)
    assert fake_llm.calls == [("q1", None), ("q2", "chat-1"), ("q3", "chat-1")]


def test_unknown_history_starts_new_chat_with_full_history(sdk, fake_llm):
    messages = [
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "an answer we never gave"},
        {"role": "user", "content": "q2"},
    ]
    _ask(sdk, messages, stream=False)
    prompt, ref = fake_llm.calls[0]
    assert ref is None
    assert "an answer we never gave" in prompt and prompt.endswith("q2")


def test_retry_of_same_turn_does_not_reuse_moved_on_chat(sdk, fake_llm):
    first = [{"role": "user", "content": "q1"}]
    answer = _ask(sdk, first, stream=False)
    follow = [*first, {"role": "assistant", "content": answer}, {"role": "user", "content": "q2"}]
    _ask(sdk, follow, stream=False)
    _ask(sdk, follow, stream=False)  # e.g. "regenerate" in the editor

    assert fake_llm.calls[1] == ("q2", "chat-1")
    assert fake_llm.calls[2][1] is None  # chat-1 already moved past this point


def test_gone_chat_restarts_with_full_history(sdk, fake_llm):
    first = [{"role": "user", "content": "q1"}]
    answer = _ask(sdk, first, stream=True)
    fake_llm.gone.add("chat-1")  # e.g. its tab was closed

    follow = [*first, {"role": "assistant", "content": answer}, {"role": "user", "content": "q2"}]
    assert _ask(sdk, follow, stream=True) == "fake answer"
    prompt, ref = fake_llm.calls[-1]
    assert ref is None
    assert "q1" in prompt and prompt.endswith("q2")


def test_failed_stream_is_not_remembered(sdk, fake_llm, client):
    fake_llm.error, fake_llm.error_after = LLMTimeoutError("too slow"), 1
    first = [{"role": "user", "content": "q1"}]
    with client.stream(
        "POST", "/v1/chat/completions", json={"model": "m", "messages": first, "stream": True}
    ) as r:
        list(r.iter_lines())
    assert len(client.app.state.conversation_store) == 0


# --- tool calling (Continue Agent mode) ---

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file",
            "parameters": {
                "type": "object",
                "properties": {"filepath": {"type": "string"}},
                "required": ["filepath"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_new_file",
            "description": "Create a file",
            "parameters": {
                "type": "object",
                "properties": {"filepath": {"type": "string"}, "contents": {"type": "string"}},
            },
        },
    },
]
READ_CALL = '```tool_call\n{"name": "read_file", "arguments": {"filepath": "index.html"}}\n```'


@pytest.mark.parametrize("stream", [False, True])
def test_tool_call_is_returned_as_openai_tool_calls(sdk, fake_llm, stream):
    fake_llm.chunks = ["Let me look at the file.\n", READ_CALL[:20], READ_CALL[20:]]
    messages = [{"role": "user", "content": "implement a login page in index.html"}]
    if stream:
        chunks = list(
            sdk.chat.completions.create(model="m", messages=messages, tools=TOOLS, stream=True)
        )
        content = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
        calls = [tc for c in chunks if c.choices for tc in (c.choices[0].delta.tool_calls or [])]
        finish = [c.choices[0].finish_reason for c in chunks if c.choices][-1]
    else:
        choice = sdk.chat.completions.create(model="m", messages=messages, tools=TOOLS).choices[0]
        content, calls, finish = (
            choice.message.content,
            choice.message.tool_calls,
            choice.finish_reason,
        )

    assert content.strip() == "Let me look at the file."
    assert finish == "tool_calls"
    assert len(calls) == 1 and calls[0].id.startswith("call_")
    assert calls[0].function.name == "read_file"
    assert json.loads(calls[0].function.arguments) == {"filepath": "index.html"}
    prompt = fake_llm.prompts[0]
    assert "# Commands you can run" in prompt and "### read_file" in prompt
    assert prompt.endswith("implement a login page in index.html")


def test_agent_loop_continues_same_chat_with_tool_results(sdk, fake_llm):
    messages = [
        {"role": "system", "content": "You are Continue's agent."},
        {"role": "user", "content": "implement a login page in index.html"},
    ]
    # 1) model asks to read the file
    fake_llm.chunks = [READ_CALL]
    choice = sdk.chat.completions.create(model="m", messages=messages, tools=TOOLS).choices[0]
    call = choice.message.tool_calls[0]

    # 2) Continue runs the tool and sends the result back (content null, like Continue)
    messages += [
        {"role": "assistant", "content": None, "tool_calls": [call.model_dump()]},
        {"role": "tool", "tool_call_id": call.id, "content": "<html><body></body></html>"},
    ]
    fake_llm.chunks = ["Done: added the login form."]
    final = sdk.chat.completions.create(model="m", messages=messages, tools=TOOLS).choices[0]

    assert final.finish_reason == "stop"
    assert final.message.content == "Done: added the login form."
    prompt, ref = fake_llm.calls[1]
    assert ref == "chat-1"  # same ChatGPT chat
    assert "`read_file` returned:\n<html><body></body></html>" in prompt
    assert "Reminder" in prompt
    assert "# Commands you can run" not in prompt  # already taught in this chat


def test_changed_tools_start_a_new_chat(sdk, fake_llm):
    messages = [{"role": "user", "content": "hi"}]
    answer = sdk.chat.completions.create(model="m", messages=messages, tools=TOOLS)
    messages += [
        {"role": "assistant", "content": answer.choices[0].message.content},
        {"role": "user", "content": "again"},
    ]
    sdk.chat.completions.create(model="m", messages=messages, tools=TOOLS[:1])
    assert fake_llm.calls[1][1] is None


def test_tool_choice_none_disables_tools(sdk, fake_llm):
    fake_llm.chunks = [READ_CALL]
    choice = sdk.chat.completions.create(
        model="m", messages=[{"role": "user", "content": "x"}], tools=TOOLS, tool_choice="none"
    ).choices[0]
    assert choice.finish_reason == "stop" and choice.message.tool_calls is None
    assert "# Commands you can run" not in fake_llm.prompts[0]


# Missing comma: not repairable, so the model is asked to resend it.
BROKEN_CALL = '```tool_call\n{"name": "read_file" "arguments": {"filepath": "index.html"}}\n```'


@pytest.mark.parametrize("stream", [False, True])
def test_invalid_tool_call_is_corrected_in_same_chat(sdk, fake_llm, stream):
    fake_llm.replies = [["Reading it.\n", BROKEN_CALL], [READ_CALL]]
    messages = [{"role": "user", "content": "fix index.html"}]
    if stream:
        chunks = list(
            sdk.chat.completions.create(model="m", messages=messages, tools=TOOLS, stream=True)
        )
        content = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
        calls = [tc for c in chunks if c.choices for tc in (c.choices[0].delta.tool_calls or [])]
    else:
        message = (
            sdk.chat.completions.create(model="m", messages=messages, tools=TOOLS)
            .choices[0]
            .message
        )
        content, calls = message.content, message.tool_calls

    assert [c.function.name for c in calls] == ["read_file"]
    assert "tool_call" not in content  # the broken block was replaced, not shown
    correction, ref = fake_llm.calls[1]
    assert ref == "chat-1" and "could not run your last tool_call" in correction


def test_uncorrectable_tool_call_stays_visible(sdk, fake_llm):
    fake_llm.replies = [[BROKEN_CALL], ["sorry, cannot"]]
    choice = sdk.chat.completions.create(
        model="m", messages=[{"role": "user", "content": "x"}], tools=TOOLS
    ).choices[0]
    assert choice.finish_reason == "stop" and choice.message.tool_calls is None
    assert "```tool_call" in choice.message.content


DONE_TOOL = {
    "type": "function",
    "function": {
        "name": "done",
        "description": "Finish the task",
        "parameters": {"type": "object", "properties": {"summary": {"type": "string"}}},
    },
}
DONE_CALL = '```tool_call\n{"name": "done", "arguments": {"summary": "Hi"}}\n```'


@pytest.mark.parametrize("stream", [False, True])
def test_command_named_as_text_is_asked_for_in_same_chat(sdk, fake_llm, stream):
    # Told to "finish with done", ChatGPT tends to end with the bare word instead of a block.
    fake_llm.replies = [["Hi there!\n\n", "done"], [DONE_CALL]]
    messages = [{"role": "user", "content": "say hi, then finish with done"}]
    if stream:
        chunks = list(
            sdk.chat.completions.create(
                model="m", messages=messages, tools=[DONE_TOOL], stream=True
            )
        )
        content = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
        calls = [tc for c in chunks if c.choices for tc in (c.choices[0].delta.tool_calls or [])]
        finish = [c.choices[0].finish_reason for c in chunks if c.choices][-1]
    else:
        choice = sdk.chat.completions.create(model="m", messages=messages, tools=[DONE_TOOL])
        content, calls = choice.choices[0].message.content, choice.choices[0].message.tool_calls
        finish = choice.choices[0].finish_reason

    assert finish == "tool_calls"
    assert [(c.function.name, json.loads(c.function.arguments)) for c in calls] == [
        ("done", {"summary": "Hi"})
    ]
    assert content.startswith("Hi there!")
    prompt, ref = fake_llm.calls[1]
    assert ref == "chat-1" and "You wrote `done` as plain text" in prompt


def test_command_named_as_text_stays_text_if_model_does_not_call_it(sdk, fake_llm):
    fake_llm.replies = [["All finished.\n**done**"], ["ok"]]
    choice = sdk.chat.completions.create(
        model="m", messages=[{"role": "user", "content": "x"}], tools=[DONE_TOOL]
    ).choices[0]
    assert choice.finish_reason == "stop" and choice.message.tool_calls is None
    assert choice.message.content == "All finished.\n**done**"


def test_tool_name_inside_a_sentence_is_not_a_call(sdk, fake_llm):
    fake_llm.chunks = ["I am done with the task."]
    choice = sdk.chat.completions.create(
        model="m", messages=[{"role": "user", "content": "x"}], tools=[DONE_TOOL]
    ).choices[0]
    assert choice.finish_reason == "stop" and len(fake_llm.calls) == 1
