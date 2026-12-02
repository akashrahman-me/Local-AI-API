import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Locator, Page, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.clients.base import Conversation
from app.clients.chatgpt_web import selectors as sel
from app.clients.chatgpt_web.stream_parser import ConversationStreamParser
from app.clients.user_agent import UserAgentRotator
from app.core.exceptions import (
    ConversationNotFoundError,
    LLMClientError,
    LLMTimeoutError,
    LLMUnavailableError,
)

logger = logging.getLogger(__name__)

_HOOK_JS = (Path(__file__).parent / "capture_hook.js").read_text()
_BINDING = "__localaiCapture"
# An accepted Enter clears the composer within ~0.1s (measured). If our text is still there
# after this long and no reply started, the keypress was lost, and pressing again is safe.
_RESEND_AFTER = 2.0
_MAX_SENDS = 3


@dataclass
class _Tab:
    """One browser tab holding one ChatGPT chat."""

    page: Page
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    events: asyncio.Queue[dict[str, Any]] | None = None
    last_used: float = field(default_factory=time.monotonic)
    loaded: bool = False


class ChatGPTWebClient:
    """Answers prompts by driving chatgpt.com in a real browser via Playwright.

    Each conversation lives in its own tab, so follow-ups go into the same ChatGPT chat and
    different conversations run in parallel. The page sends the message itself; the reply
    is read from the page's own network stream (capture_hook.js -> stream_parser.py).

    At most `max_tabs` conversation tabs stay open. When a new one is needed, the least
    recently used idle tab is closed, and continuing that conversation then raises
    ConversationNotFoundError.
    """

    name = "chatgpt-web"

    def __init__(
        self,
        *,
        url: str,
        user_data_dir: Path,
        channel: str | None,
        headless: bool,
        max_tabs: int,
        response_timeout: float,
        page_load_timeout: float,
        stream_start_timeout: float,
        random_user_agent: bool = False,
    ) -> None:
        self._url = url
        self._user_data_dir = user_data_dir
        self._channel = channel or None
        self._headless = headless
        self._max_tabs = max_tabs
        self._response_timeout = response_timeout
        self._page_load_timeout = page_load_timeout
        self._stream_start_timeout = stream_start_timeout
        self._user_agents = UserAgentRotator() if random_user_agent else None

        self._browser_lock = asyncio.Lock()  # guards launch, tab creation and eviction
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._tabs: dict[str, _Tab] = {}

    # --- LLMClient ---

    async def stream(
        self, prompt: str, conversation: Conversation | None = None
    ) -> AsyncIterator[str]:
        tab_id, tab = await self._acquire_tab(conversation)
        async with tab.lock:
            try:
                async for delta in self._send(tab, prompt):
                    yield delta
                tab.last_used = time.monotonic()
                if conversation is not None:
                    conversation.ref = tab_id
            except PlaywrightTimeoutError as exc:
                await self._close_tab(tab_id)
                raise LLMUnavailableError(
                    "ChatGPT page did not become ready. It may need a human-verification "
                    "step in the open browser window."
                ) from exc
            except PlaywrightError as exc:
                await self._close_tab(tab_id)
                raise LLMClientError(f"Browser error: {exc.message}") from exc
            finally:
                tab.events = None
                if conversation is None:
                    await self._close_tab(tab_id)

    async def close(self) -> None:
        async with self._browser_lock:
            await self._shutdown()

    # --- tabs ---

    async def _acquire_tab(self, conversation: Conversation | None) -> tuple[str, _Tab]:
        async with self._browser_lock:
            context = await self._ensure_context()
            if conversation is not None and conversation.ref is not None:
                tab = self._tabs.get(conversation.ref)
                if tab is None or tab.page.is_closed():
                    self._tabs.pop(conversation.ref, None)
                    raise ConversationNotFoundError(
                        f"ChatGPT tab for conversation {conversation.ref} is gone"
                    )
                return conversation.ref, tab
            await self._make_room()
            tab_id = uuid.uuid4().hex
            self._tabs[tab_id] = _Tab(page=await context.new_page())
            return tab_id, self._tabs[tab_id]

    async def _make_room(self) -> None:
        while len(self._tabs) >= self._max_tabs:
            idle = [(t.last_used, tid) for tid, t in self._tabs.items() if not t.lock.locked()]
            if not idle:
                raise LLMUnavailableError(f"All {self._max_tabs} ChatGPT tabs are busy")
            _, oldest = min(idle)
            logger.info("Closing least recently used ChatGPT tab %s", oldest)
            await self._close_tab(oldest)

    async def _close_tab(self, tab_id: str) -> None:
        tab = self._tabs.pop(tab_id, None)
        if tab is None or tab.page.is_closed():
            return
        try:
            await tab.page.close()
        except PlaywrightError:
            logger.debug("Tab %s was already gone", tab_id)

    # --- browser ---

    async def _ensure_context(self) -> BrowserContext:
        if self._context is not None:
            return self._context
        try:
            self._user_data_dir.mkdir(parents=True, exist_ok=True)
            user_agent = self._user_agents.next() if self._user_agents else None
            self._playwright = await async_playwright().start()
            context = await self._playwright.chromium.launch_persistent_context(
                str(self._user_data_dir),
                channel=self._channel,
                headless=self._headless,
                viewport={"width": 1280, "height": 800},
                user_agent=user_agent,
            )
            await context.expose_binding(_BINDING, self._on_capture_event)
            pattern = json.dumps(sel.STREAM_URL_PATTERN)
            await context.add_init_script(f"window.__localaiStreamPattern = {pattern};\n{_HOOK_JS}")
            context.on("close", lambda _: self._on_context_closed(context))
        except PlaywrightError as exc:
            await self._shutdown()
            raise LLMUnavailableError(f"Could not launch browser: {exc.message}") from exc
        self._context = context
        logger.info(
            "Launched browser (profile %s, user-agent %s)",
            self._user_data_dir,
            user_agent or "default",
        )
        return context

    def _on_context_closed(self, context: BrowserContext) -> None:
        if self._context is not context:
            return  # we closed it ourselves in _shutdown()
        # The user closed the browser window: forget it so the next request relaunches.
        logger.warning("Browser was closed; it will be relaunched on the next request")
        self._context = None
        self._tabs.clear()

    async def _shutdown(self) -> None:
        context, playwright = self._context, self._playwright
        self._context, self._playwright = None, None
        self._tabs.clear()
        if context is not None:
            try:
                await context.close()
            except PlaywrightError:
                logger.debug("Browser context was already closed")
        if playwright is not None:
            await playwright.stop()

    def _on_capture_event(self, source: dict[str, Any], event: dict[str, Any]) -> None:
        page = source.get("page")
        for tab in self._tabs.values():
            if tab.page is page:
                if tab.events is not None:
                    tab.events.put_nowait(event)
                return

    # --- one message ---

    async def _send(self, tab: _Tab, prompt: str) -> AsyncIterator[str]:
        load_ms = self._page_load_timeout * 1000
        if not tab.loaded:
            await tab.page.goto(self._url, wait_until="domcontentloaded", timeout=load_ms)
            tab.loaded = True
        composer = tab.page.locator(sel.COMPOSER).first
        await composer.wait_for(state="visible", timeout=load_ms)
        # The page may still be finishing the previous reply after its stream ended.
        await tab.page.locator(sel.STOP_BUTTON).wait_for(state="hidden", timeout=load_ms)

        tab.events = asyncio.Queue()
        deadline = time.monotonic() + self._response_timeout
        await composer.fill(prompt)
        start = await self._submit(tab.events, composer, prompt, deadline)
        emitted = False
        async for delta in self._read_stream(tab.events, start, deadline):
            emitted = True
            yield delta
        if not emitted:
            raise LLMClientError("ChatGPT's reply stream contained no text")

    async def _submit(
        self, events: asyncio.Queue[dict[str, Any]], composer: Locator, prompt: str, deadline: float
    ) -> dict[str, Any]:
        """Press Enter and wait for the reply stream to start.

        Enter is sometimes not taken (the page is busy or not ready yet). A sent message clears
        the composer at once, so Enter is pressed again only while the composer still holds
        text: a message is never sent twice.
        """
        start_deadline = min(deadline, time.monotonic() + self._stream_start_timeout)
        sends = 0
        while True:
            if sends < _MAX_SENDS:
                if sends and not (await composer.input_value()).strip():
                    sends = _MAX_SENDS  # it was taken; just wait for the stream
                else:
                    if sends:
                        logger.warning("Enter did not send the message; pressing it again")
                    await composer.press("Enter")
                    sends += 1
            wait_until = start_deadline
            if sends < _MAX_SENDS:
                wait_until = min(start_deadline, time.monotonic() + _RESEND_AFTER)
            start = await self._wait_for_stream_start(events, wait_until)
            if start is not None:
                status = start.get("status", 200)
                if status >= 400:
                    raise LLMUnavailableError(
                        f"ChatGPT rejected the message (HTTP {status}). A message of "
                        f"{len(prompt)} characters may be too long for chatgpt.com "
                        "(it refuses roughly 150,000 or more)."
                        if status in (400, 413)
                        else f"ChatGPT rejected the message (HTTP {status})"
                    )
                return start
            if time.monotonic() >= start_deadline:
                raise LLMUnavailableError(
                    f"ChatGPT did not start replying within {self._stream_start_timeout:.0f}s. "
                    "The page may need attention in the browser window, or its network API "
                    "changed (see selectors.STREAM_URL_PATTERN)."
                )

    @staticmethod
    async def _wait_for_stream_start(
        events: asyncio.Queue[dict[str, Any]], until: float
    ) -> dict[str, Any] | None:
        """The reply stream's start event, or None if it hasn't come by `until`."""
        while (remaining := until - time.monotonic()) > 0:
            try:
                event = await asyncio.wait_for(events.get(), timeout=remaining)
            except TimeoutError:
                break
            if event.get("kind") == "start":
                return event
        return None

    async def _read_stream(
        self, events: asyncio.Queue[dict[str, Any]], start: dict[str, Any], deadline: float
    ) -> AsyncIterator[str]:
        parser = ConversationStreamParser()
        while not parser.done:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LLMTimeoutError(
                    f"ChatGPT reply did not finish within {self._response_timeout:.0f}s "
                    f"(partial reply was {len(parser.text)} chars)"
                )
            try:
                event = await asyncio.wait_for(events.get(), timeout=remaining)
            except TimeoutError:
                continue
            if event.get("id") != start["id"]:
                continue
            kind = event.get("kind")
            if kind == "chunk":
                for delta in parser.feed(event.get("data", "")):
                    yield delta
            elif kind == "end":
                break
            elif kind == "error":
                raise LLMClientError(f"Reply stream failed: {event.get('data')}")
        for delta in parser.finish():
            yield delta
