"""Real end-to-end test: API -> Playwright -> chatgpt.com -> API.

Opens a browser window and talks to ChatGPT, so it is skipped by default.
Run with:  uv run pytest -m e2e
"""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def live_client():
    with TestClient(create_app()) as c:
        yield c


def test_short_answer(live_client):
    response = live_client.post(
        "/api/v1/chat",
        json={"prompt": "Reply with exactly this token and nothing else: ZEBRA-7731"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "chatgpt-web"
    assert "ZEBRA-7731" in body["answer"]
    # The captured text must be the reply only, not the prompt echoed back.
    assert "Reply with exactly" not in body["answer"]


def test_long_streamed_answer_is_complete(live_client):
    # A multi-line answer streams for a while; the client must wait for the end, not
    # return a partial reply.
    response = live_client.post(
        "/api/v1/chat",
        json={
            "prompt": "List the numbers 1 to 30, one per line, each followed by its square, "
            "formatted like '7 -> 49'. After the last line write END-OF-LIST."
        },
    )
    assert response.status_code == 200, response.text
    answer = response.json()["answer"]
    assert "30 -> 900" in answer
    assert "END-OF-LIST" in answer


def test_second_request_reuses_browser(live_client):
    response = live_client.post(
        "/api/v1/chat", json={"prompt": "What is 12 + 30? Reply with the number only."}
    )
    assert response.status_code == 200, response.text
    assert "42" in response.json()["answer"]
