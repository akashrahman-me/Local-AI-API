"""OpenAI tool calling on top of a text-only chat model.

The model is told about the tools in its prompt and asked to request a call with a fenced
code block (code blocks reach us verbatim through ChatGPT's stream):

    ```tool_call
    {"name": "read_file", "arguments": {"filepath": "index.html"}}
    ```

Those blocks are parsed out of the reply and returned as OpenAI `tool_calls`. The client
(e.g. Continue in Agent mode) runs them and sends the results back as `tool` messages.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from app.schemas.openai import FunctionCall, Tool, ToolCall, new_tool_call_id

logger = logging.getLogger(__name__)

_MARK = "```tool_call"
_MARK_AT_LINE_START = re.compile(r"^[ \t]*```tool_call", re.MULTILINE)
_BLOCK = re.compile(
    r"^[ \t]*```tool_call[^\n]*\n(?P<body>.*?)^[ \t]*```[ \t]*$", re.MULTILINE | re.DOTALL
)

FOLLOW_UP_REMINDER = (
    "(Reminder: to run a command, write its ```tool_call block as instructed; the app runs it. "
    "Reply without one only when no command is needed.)"
)


def tool_instructions(tools: list[Tool], tool_choice: str | dict[str, Any] | None) -> str:
    """The prompt section that teaches the model the tools and the call format.

    Framed as plain-text commands run by the app (an editor, a browser extension, ...): told
    about "tools", ChatGPT assumes its own built-in tools are meant and refuses because they
    aren't connected. Instructions that say to use a command (Nanobrowser's "finish with
    done") must be tied to the block format, or ChatGPT writes the command's name as text.
    """
    listing = "\n\n".join(_describe(tool) for tool in tools)
    lines = [
        "# Commands you can run",
        "",
        "You are talking to an app (such as a code editor or a browser extension) that acts "
        "for the user. You can't see or change things yourself, but the app runs commands that "
        "you write as plain text: when your reply contains a fenced code block with the "
        "language `tool_call`, the app executes it and sends you the result in the next "
        "message. No special access is needed. Just write the block. Whenever these "
        "instructions tell you to use, call or finish with one of the commands below, do it by "
        "writing its tool_call block. Never ask the user to do it for you or say you can't "
        "access it; use a command instead.",
        "",
        f"For example, to call `{tools[0].function.name}`, reply with:",
        "",
        render_call(tools[0].function.name, _example_arguments(tools[0])),
        "",
        "Rules:",
        '- Each block holds one JSON object with "name" and "arguments", written on one line. '
        "Escape quotes and newlines inside strings, and close every brace.",
        "- Write several blocks to run several commands at once.",
        '- "arguments" must follow the command\'s parameter schema below.',
        "- After your tool_call block(s), stop. The results arrive in the next message.",
        "- Only tool_call blocks are run. Writing a command's name in plain text does nothing.",
        "- When no command is needed (or the task is done), answer normally without "
        "tool_call blocks.",
    ]
    forced = _forced_tool(tool_choice)
    if forced:
        lines.append(f"- In your next reply you must call `{forced}`.")
    elif tool_choice == "required":
        lines.append("- In your next reply you must run at least one command.")
    lines += ["", "## Available commands", "", listing]
    return "\n".join(lines)


def render_call(name: str, arguments: dict[str, Any]) -> str:
    """A call as the model writes it. Also the canonical text for session history."""
    payload = json.dumps({"name": name, "arguments": arguments}, ensure_ascii=False, sort_keys=True)
    return f"{_MARK}\n{payload}\n```"


def assistant_text(content: str, calls: list[ToolCall]) -> str:
    """Canonical text of an assistant turn (content followed by its tool calls)."""
    blocks = [render_call(c.function.name, _arguments(c.function.arguments)) for c in calls]
    return "\n\n".join(part for part in [content.strip(), *blocks] if part)


@dataclass
class InvalidBlock:
    raw: str  # the whole block as the model wrote it
    error: str


@dataclass
class ParsedToolCalls:
    text: str  # reply text outside valid blocks (invalid blocks stay in it)
    calls: list[ToolCall] = field(default_factory=list)
    invalid: list[InvalidBlock] = field(default_factory=list)

    def without_invalid(self) -> str:
        text = self.text
        for block in self.invalid:
            text = text.replace(block.raw, "")
        return text.strip()


def correction_prompt(invalid: list[InvalidBlock]) -> str:
    """Asks the model to resend tool_call blocks that couldn't be parsed."""
    problems = "\n".join(f"- {block.error}" for block in invalid)
    return (
        "The app could not run your last tool_call block(s):\n"
        f"{problems}\n\n"
        "Resend only the corrected ```tool_call block(s), with complete and valid JSON on one "
        "line (escape quotes and newlines inside strings, close every brace). No other text."
    )


def named_command(text: str, tool_names: set[str]) -> str | None:
    """The command a reply names on its last line instead of calling it, if any.

    Told to "finish with done", ChatGPT often ends its reply with the bare word `done`
    (seen live with Nanobrowser). Only a whole last line equal to a command's name counts.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return None
    name = lines[-1].strip().strip("`*_.:!").strip()
    return name if name in tool_names else None


def call_named_prompt(name: str) -> str:
    """Asks the model to send the block for a command it only named."""
    return (
        f"You wrote `{name}` as plain text, but the app only runs ```tool_call blocks. "
        f"Send the ```tool_call block for `{name}` now, with its arguments. No other text."
    )


class ToolCallSplitter:
    """Streams reply text while holding back tool_call blocks.

    Text before the first ```tool_call block is passed through as it arrives, except a
    trailing partial line that could still turn into the marker. From the marker on,
    everything is buffered and parsed by `finish()`.
    """

    def __init__(self, tool_names: set[str]) -> None:
        self._tool_names = tool_names
        self._pending = ""  # held-back partial last line
        self._tail: str | None = None  # text from the first marker on

    def feed(self, delta: str) -> str:
        if self._tail is not None:
            self._tail += delta
            return ""
        text = self._pending + delta
        match = _MARK_AT_LINE_START.search(text)
        if match:
            self._tail, self._pending = text[match.start() :], ""
            return text[: match.start()]
        line_start = text.rfind("\n") + 1
        last_line = text[line_start:].lstrip(" \t")
        if last_line and _MARK.startswith(last_line):
            self._pending = text[line_start:]
            return text[:line_start]
        self._pending = ""
        return text

    def finish(self) -> ParsedToolCalls:
        """The text after what feed() returned, plus the parsed tool calls."""
        if self._tail is None:
            rest, self._pending = self._pending, ""
            return ParsedToolCalls(text=rest)
        return parse_tool_calls(self._tail, self._tool_names)


def parse_tool_calls(text: str, tool_names: set[str]) -> ParsedToolCalls:
    """Split text into valid tool calls and the rest. Invalid blocks stay in the text."""
    calls: list[ToolCall] = []
    invalid: list[InvalidBlock] = []
    kept: list[str] = []
    position = 0
    for block in _BLOCK.finditer(text):
        kept.append(text[position : block.start()])
        try:
            calls.append(_to_call(block.group("body"), tool_names))
        except ValueError as exc:
            logger.warning("Invalid tool_call block (%s): %.200s", exc, block.group("body"))
            invalid.append(InvalidBlock(raw=block.group(0), error=str(exc)))
            kept.append(block.group(0))  # keep it visible
        position = block.end()
    kept.append(text[position:])
    return ParsedToolCalls(text="".join(kept).strip(), calls=calls, invalid=invalid)


def _to_call(body: str, tool_names: set[str]) -> ToolCall:
    data = _load_json(body)
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        raise ValueError('a tool_call block must be a JSON object with a "name"')
    name = data["name"]
    if name not in tool_names:
        raise ValueError(f"unknown tool {name!r}")
    arguments = _arguments(data.get("arguments", {}))
    return ToolCall(
        id=new_tool_call_id(),
        function=FunctionCall(name=name, arguments=json.dumps(arguments, ensure_ascii=False)),
    )


def _load_json(body: str) -> Any:
    """Parse JSON, repairing the slips models make in long blocks.

    - raw newlines/tabs inside strings (allowed via strict=False)
    - missing closing braces/brackets at the end (e.g. `..."}` instead of `..."}}`)
    """
    body = body.strip()
    try:
        return json.loads(body, strict=False)
    except json.JSONDecodeError as first_error:
        repaired = body + _missing_closers(body)
        if repaired != body:
            try:
                return json.loads(repaired, strict=False)
            except json.JSONDecodeError:
                pass
        raise ValueError(f"invalid JSON: {first_error}") from first_error


def _missing_closers(text: str) -> str:
    """The closing brackets needed to balance `text`, ignoring brackets inside strings."""
    stack: list[str] = []
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "{[":
            stack.append("}" if char == "{" else "]")
        elif char in "}]" and stack and stack[-1] == char:
            stack.pop()
    if in_string:
        return ""  # an unterminated string isn't a safe repair
    return "".join(reversed(stack))


def _arguments(raw: Any) -> dict[str, Any]:
    value = _load_json(raw) if isinstance(raw, str) else raw
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("tool arguments must be a JSON object")
    return value


def _describe(tool: Tool) -> str:
    fn = tool.function
    schema = json.dumps(fn.parameters or {"type": "object", "properties": {}}, ensure_ascii=False)
    description = (fn.description or "").strip()
    return f"### {fn.name}\n{description}\nParameters (JSON schema): {schema}".replace("\n\n", "\n")


def _example_arguments(tool: Tool) -> dict[str, Any]:
    params = tool.function.parameters or {}
    names = params.get("required") or list((params.get("properties") or {}).keys())[:1]
    return {name: "..." for name in names}


def _forced_tool(tool_choice: str | dict[str, Any] | None) -> str | None:
    if isinstance(tool_choice, dict):
        return (tool_choice.get("function") or {}).get("name")
    return None
