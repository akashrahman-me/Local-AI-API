import pytest

from app.core.exceptions import LLMClientError, LLMTimeoutError, LLMUnavailableError


def test_chat_returns_answer(client, fake_llm):
    response = client.post("/api/v1/chat", json={"prompt": "  hi there  "})
    assert response.status_code == 200
    assert response.json() == {"answer": "fake answer", "provider": "fake"}
    assert fake_llm.prompts == ["hi there"]


def test_chat_rejects_empty_prompt(client):
    assert client.post("/api/v1/chat", json={"prompt": ""}).status_code == 422
    assert client.post("/api/v1/chat", json={}).status_code == 422


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (LLMUnavailableError("needs login"), 503),
        (LLMTimeoutError("too slow"), 504),
        (LLMClientError("boom"), 502),
    ],
)
def test_chat_maps_client_errors(client, fake_llm, error, status):
    fake_llm.error = error
    response = client.post("/api/v1/chat", json={"prompt": "hi"})
    assert response.status_code == status
    assert response.json() == {"error": type(error).__name__, "detail": error.message}


def test_client_closed_on_shutdown(fake_llm):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app(llm_client=fake_llm)):
        pass
    assert fake_llm.closed
