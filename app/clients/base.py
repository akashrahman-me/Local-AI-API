from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass
class Conversation:
    """A provider-side chat that can be continued.

    `ref` is the client's handle for it. It is None before the first reply, and the client
    sets it once a reply finishes. `version` counts replies recorded by the service, so a
    stale copy of the history can't continue a chat that has moved on (see ConversationStore).
    """

    ref: str | None = None
    version: int = 0


class LLMClient(Protocol):
    """Anything that can answer a prompt. Services depend on this, not on a concrete provider."""

    name: str

    def stream(self, prompt: str, conversation: Conversation | None = None) -> AsyncIterator[str]:
        """Yield the reply as text deltas, in order. Joined, they form the full reply.

        - No conversation: a one-off chat.
        - Conversation without `ref`: a new chat; `ref` is set after the reply.
        - Conversation with `ref`: the prompt is the next message of that chat. If the chat
          is gone, raise ConversationNotFoundError before yielding anything.
        """
        ...

    async def close(self) -> None: ...
