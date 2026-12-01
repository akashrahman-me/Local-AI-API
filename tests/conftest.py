from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


class FakeLLMClient:
    name = "fake"

    def __init__(self, answer: str = "fake answer", error: Exception | None = None) -> None:
        self.answer = answer
        self.error = error
        self.prompts: list[str] = []
        self.closed = False

    async def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return self.answer

    async def close(self) -> None:
        self.closed = True


@pytest.fixture
def fake_llm() -> FakeLLMClient:
    return FakeLLMClient()


@pytest.fixture
def client(fake_llm: FakeLLMClient) -> Iterator[TestClient]:
    with TestClient(create_app(llm_client=fake_llm)) as c:
        yield c
