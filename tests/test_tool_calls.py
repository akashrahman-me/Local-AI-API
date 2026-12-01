import json

from app.schemas.openai import FunctionCall, Tool, ToolCall
from app.services.tool_calls import (
    ToolCallSplitter,
    assistant_text,
    parse_tool_calls,
    render_call,
    tool_instructions,
)

NAMES = {"read_file", "create_new_file"}


def _stream(splitter, text, size):
    out = "".join(splitter.feed(text[i : i + size]) for i in range(0, len(text), size))
    parsed = splitter.finish()
    return out, parsed.text, parsed.calls


def test_instructions_list_tools_and_format():
    tools = [
        Tool.model_validate(
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a file",
                    "parameters": {
                        "type": "object",
                        "properties": {"filepath": {"type": "string"}},
                    },
                },
            }
        )
    ]
    text = tool_instructions(tools, None)
    assert "### read_file" in text and "Read a file" in text and '"filepath"' in text
    assert "```tool_call" in text
    assert "must call" not in text
    assert '{"arguments": {"filepath": "..."}, "name": "read_file"}' in text
    assert "you must call `read_file`" in tool_instructions(
        tools, {"type": "function", "function": {"name": "read_file"}}
    )


def test_parse_calls_and_keep_surrounding_text():
    text = (
        "I'll read it first.\n\n"
        + render_call("read_file", {"filepath": "index.html"})
        + "\n\n"
        + render_call("create_new_file", {"filepath": "a.css", "contents": "```css\nx{}\n```"})
        + "\n"
    )
    parsed = parse_tool_calls(text, NAMES)
    content, calls = parsed.text, parsed.calls
    assert content == "I'll read it first."
    assert [c.function.name for c in calls] == ["read_file", "create_new_file"]
    assert json.loads(calls[1].function.arguments)["contents"] == "```css\nx{}\n```"
    assert calls[0].id.startswith("call_") and calls[0].id != calls[1].id


def test_invalid_blocks_stay_as_text():
    bad_json = "```tool_call\n{not json}\n```"
    unknown = render_call("rm_rf", {})
    parsed = parse_tool_calls(f"{bad_json}\n{unknown}", NAMES)
    assert parsed.calls == []
    assert "{not json}" in parsed.text and "rm_rf" in parsed.text
    assert [b.raw for b in parsed.invalid] == [bad_json, unknown]
    assert "invalid JSON" in parsed.invalid[0].error
    assert "unknown tool 'rm_rf'" in parsed.invalid[1].error
    assert parsed.without_invalid() == ""


def test_repairs_missing_closing_brace_like_chatgpt_writes():
    # Real failure: a long edit ended with `"}` instead of `"}}`.
    body = (
        '{"name":"create_new_file","arguments":{"filepath":"index.html",'
        '"contents":"<p class=\\"a{b}\\">x</p>"}'
    )
    parsed = parse_tool_calls(f"```tool_call\n{body}\n```", NAMES)
    assert parsed.invalid == []
    assert json.loads(parsed.calls[0].function.arguments)["contents"] == '<p class="a{b}">x</p>'


def test_repairs_raw_newlines_inside_strings():
    body = (
        '{"name": "create_new_file", "arguments": {"filepath": "a.txt", '
        '"contents": "line1\nline2"}}'
    )
    parsed = parse_tool_calls(f"```tool_call\n{body}\n```", NAMES)
    assert json.loads(parsed.calls[0].function.arguments)["contents"] == "line1\nline2"


def test_does_not_guess_unterminated_strings():
    parsed = parse_tool_calls(
        '```tool_call\n{"name": "read_file", "arguments": {"filepath": "a\n```', NAMES
    )
    assert parsed.calls == [] and len(parsed.invalid) == 1


def test_splitter_streams_text_and_holds_back_calls():
    text = "Reading the file now.\n" + render_call("read_file", {"filepath": "index.html"})
    for size in (1, 3, 7, 1000):
        out, rest, calls = _stream(ToolCallSplitter(NAMES), text, size)
        assert out + rest == "Reading the file now.\n"
        assert "tool_call" not in out
        assert [c.function.name for c in calls] == ["read_file"]


def test_splitter_passes_plain_text_and_code_untouched():
    text = "Here:\n```html\n<p>hi</p>\n```\nDone ``` inline."
    for size in (1, 4, 1000):
        out, rest, calls = _stream(ToolCallSplitter(NAMES), text, size)
        assert out + rest == text and calls == []


def test_assistant_text_is_canonical():
    call = ToolCall(
        id="call_x", function=FunctionCall(name="read_file", arguments='{"filepath":"index.html"}')
    )
    expected = "ok\n\n" + render_call("read_file", {"filepath": "index.html"})
    assert assistant_text(" ok ", [call]) == expected
