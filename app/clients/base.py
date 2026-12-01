from typing import Protocol


class LLMClient(Protocol):
    """Anything that can answer a prompt. Services depend on this, not on a concrete provider."""

    name: str

    async def ask(self, prompt: str) -> str: ...

    async def close(self) -> None: ...
