"""Sending a message in the ChatGPT tab: Enter is pressed again only when it was lost."""

import asyncio
from pathlib import Path

import pytest

from app.clients.chatgpt_web import client as client_module
from app.clients.chatgpt_web.client import ChatGPTWebClient
from app.core.exceptions import LLMUnavailableError


class FakeComposer:
    """A composer whose first `lost` Enter presses do nothing; a taken one clears it and
    (optionally) starts the reply stream with `status`."""

    def __init__(self, events: asyncio.Queue, lost: int = 0, status: int | None = 200) -> None:
        self.events, self.lost, self.status = events, lost, status
        self.value = "the prompt"
        self.presses = 0

    async def press(self, key: str) -> None:
        assert key == "Enter"
        self.presses += 1
        if self.presses <= self.lost:
            return
        self.value = ""
        if self.status is not None:
            self.events.put_nowait({"kind": "start", "id": "s1", "status": self.status})

    async def input_value(self) -> str:
        return self.value


def _client() -> ChatGPTWebClient:
    return ChatGPTWebClient(
        url="https://example.invalid/",
        user_data_dir=Path("unused"),
        channel=None,
        headless=True,
        max_tabs=1,
        response_timeout=5,
        page_load_timeout=1,
        stream_start_timeout=1,
    )


async def _submit(composer: FakeComposer) -> dict:
    loop = asyncio.get_running_loop()
    return await _client()._submit(composer.events, composer, "the prompt", loop.time() + 5)


@pytest.fixture(autouse=True)
def fast_resend(monkeypatch):
    monkeypatch.setattr(client_module, "_RESEND_AFTER", 0.05)


def test_enter_taken_first_time_is_pressed_once():
    events: asyncio.Queue = asyncio.Queue()
    composer = FakeComposer(events)
    assert asyncio.run(_submit(composer))["id"] == "s1"
    assert composer.presses == 1


def test_lost_enter_is_pressed_again():
    events: asyncio.Queue = asyncio.Queue()
    composer = FakeComposer(events, lost=1)
    assert asyncio.run(_submit(composer))["id"] == "s1"
    assert composer.presses == 2


def test_enter_is_not_pressed_again_once_the_message_was_taken():
    # Taken (composer cleared) but the stream never starts: no second send, then 503.
    events: asyncio.Queue = asyncio.Queue()
    composer = FakeComposer(events, status=None)
    with pytest.raises(LLMUnavailableError, match="did not start replying"):
        asyncio.run(_submit(composer))
    assert composer.presses == 1


def test_gives_up_after_max_presses():
    events: asyncio.Queue = asyncio.Queue()
    composer = FakeComposer(events, lost=99)
    with pytest.raises(LLMUnavailableError, match="did not start replying"):
        asyncio.run(_submit(composer))
    assert composer.presses == client_module._MAX_SENDS


def test_rejected_long_message_says_so():
    events: asyncio.Queue = asyncio.Queue()
    composer = FakeComposer(events, status=400)
    with pytest.raises(LLMUnavailableError, match="HTTP 400.*too long"):
        asyncio.run(_submit(composer))
