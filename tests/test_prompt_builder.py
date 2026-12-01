import pytest

from app.core.exceptions import InvalidRequestError
from app.schemas.openai import ChatMessage
from app.services.prompt_builder import build_prompt, to_turns


def m(role, content):
    return ChatMessage(role=role, content=content)


def test_single_user_message_is_sent_as_is():
    assert build_prompt(to_turns([m("user", "  hello  ")])) == "hello"


def test_system_history_and_current():
    turns = to_turns(
        [m("system", "Be brief."), m("user", "Hi"), m("assistant", "Hello!"), m("user", "2+2?")]
    )
    assert build_prompt(turns) == (
        "# Instructions\n\nBe brief.\n\n"
        "# Conversation so far\n\n## User\n\nHi\n\n## Assistant\n\nHello!\n\n"
        "# Current message (User)\n\n2+2?"
    )


def test_to_turns_keeps_text_parts_and_drops_empty_and_unknown():
    messages = [
        m(
            "user",
            [{"type": "text", "text": "a"}, {"type": "image_url"}, {"type": "text", "text": "b"}],
        ),
        m("assistant", ""),
        m("function", "legacy role"),
    ]
    assert to_turns(messages) == [("user", "a\nb")]


def test_requires_a_turn():
    with pytest.raises(InvalidRequestError):
        build_prompt(to_turns([m("system", "only instructions")]))
