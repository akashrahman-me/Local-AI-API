from app.core.exceptions import InvalidRequestError
from app.schemas.openai import ChatMessage
from app.services.conversation_store import Turn
from app.services.tool_calls import FOLLOW_UP_REMINDER, assistant_text

_SYSTEM_ROLES = {"system", "developer"}
_ROLE_TITLES = {"user": "User", "assistant": "Assistant", "tool": "Tool result"}


def to_turns(messages: list[ChatMessage]) -> list[Turn]:
    """Non-empty (role, text) pairs for the roles we understand, in order.

    Assistant tool calls and tool results are rendered as text, in the same format the
    model is taught to use, so a whole agent exchange can be replayed or hashed.
    """
    call_names: dict[str, str] = {}
    turns: list[Turn] = []
    for m in messages:
        if m.role == "assistant":
            calls = m.tool_calls or []
            call_names.update({c.id: c.function.name for c in calls})
            text = assistant_text(m.text(), calls)
        elif m.role == "tool":
            name = call_names.get(m.tool_call_id or "", "tool")
            text = f"`{name}` returned:\n{m.text().strip()}"
        elif m.role in _SYSTEM_ROLES or m.role == "user":
            text = m.text().strip()
        else:
            continue
        if text:
            turns.append((m.role, text))
    return turns


def build_prompt(turns: list[Turn], tools_section: str | None = None) -> str:
    """Flatten a whole history into one prompt, used when starting a new chat.

    A new ChatGPT chat knows nothing, so system instructions, the tool protocol and
    earlier turns travel inside the first prompt.
    """
    system = [t for r, t in turns if r in _SYSTEM_ROLES]
    chat = [(r, t) for r, t in turns if r in _ROLE_TITLES]
    if not chat or chat[-1][0] == "assistant":
        raise InvalidRequestError("messages must end with a user or tool message")

    *history, (role, text) = chat
    if not system and not history and not tools_section:
        return text

    sections: list[str] = []
    if system:
        sections.append("# Instructions\n\n" + "\n\n".join(system))
    if tools_section:
        sections.append(tools_section)
    if history:
        rendered = "\n\n".join(f"## {_ROLE_TITLES[r]}\n\n{t}" for r, t in history)
        sections.append("# Conversation so far\n\n" + rendered)
    sections.append(f"# Current message ({_ROLE_TITLES[role]})\n\n{text}")
    return "\n\n".join(sections)


def build_follow_up(new_turns: list[Turn], with_tools: bool) -> str:
    """The next message for a chat that already has the earlier history."""
    if len(new_turns) == 1 and new_turns[0][0] == "user":
        body = new_turns[0][1]
    else:
        body = "\n\n".join(f"## {_ROLE_TITLES[r]}\n\n{t}" for r, t in new_turns)
    return f"{body}\n\n{FOLLOW_UP_REMINDER}" if with_tools else body
