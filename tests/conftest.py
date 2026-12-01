import itertools
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient

from app.clients.base import Conversation
from app.core.exceptions import ConversationNotFoundError
from app.main import create_app


class FakeLLMClient:
    """In-memory LLMClient that behaves like a provider with resumable chats.

    Streams `chunks`, or the next entry of `replies` (one chunk list per call) while any are
    left. With `error` set, raises it after `error_after` chunks.
    `calls` records (prompt, ref the prompt was sent into or None for a new chat).
    Refs listed in `gone` raise ConversationNotFoundError, like a closed tab.
    """

    name = "fake"

    def __init__(self) -> None:
        self.chunks = ["fake ", "answer"]
        self.replies: list[list[str]] = []
        self.error: Exception | None = None
        self.error_after = 0
        self.calls: list[tuple[str, str | None]] = []
        self.gone: set[str] = set()
        self.closed = False
        self._ids = itertools.count(1)

    @property
    def prompts(self) -> list[str]:
        return [prompt for prompt, _ in self.calls]

    async def stream(
        self, prompt: str, conversation: Conversation | None = None
    ) -> AsyncIterator[str]:
        ref = conversation.ref if conversation else None
        if ref in self.gone:
            raise ConversationNotFoundError(f"{ref} is gone")
        self.calls.append((prompt, ref))
        chunks = self.replies.pop(0) if self.replies else self.chunks
        for i, chunk in enumerate(chunks):
            if self.error and i == self.error_after:
                raise self.error
            yield chunk
        if self.error and self.error_after >= len(chunks):
            raise self.error
        if conversation is not None and conversation.ref is None:
            conversation.ref = f"chat-{next(self._ids)}"

    async def close(self) -> None:
        self.closed = True


@pytest.fixture
def fake_llm() -> FakeLLMClient:
    return FakeLLMClient()


@pytest.fixture
def client(fake_llm: FakeLLMClient) -> Iterator[TestClient]:
    with TestClient(create_app(llm_client=fake_llm)) as c:
        yield c
