import asyncio
import logging
import time
from pathlib import Path

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.clients.chatgpt_web import selectors as sel
from app.core.exceptions import LLMClientError, LLMTimeoutError, LLMUnavailableError

logger = logging.getLogger(__name__)

# Reads the last assistant message: its text, whether it is marked complete, whether it is busy.
_READ_LAST_REPLY_JS = """([messageSel, contentSel, completeAttr]) => {
  const msgs = document.querySelectorAll(messageSel);
  if (!msgs.length) return { count: 0, text: "", complete: false, busy: false };
  const last = msgs[msgs.length - 1];
  const content = last.querySelector(contentSel) || last;
  return {
    count: msgs.length,
    text: content.innerText.trim(),
    complete: last.hasAttribute(completeAttr),
    busy: !!last.querySelector('[aria-busy="true"]'),
  };
}"""


class ChatGPTWebClient:
    """Answers prompts by driving chatgpt.com in a real browser via Playwright.

    The browser starts lazily on the first request and is reused afterwards. Requests are
    serialised with a lock because they share one page. Each request opens a new chat.
    """

    name = "chatgpt-web"

    def __init__(
        self,
        *,
        url: str,
        user_data_dir: Path,
        channel: str | None,
        headless: bool,
        response_timeout: float,
        page_load_timeout: float,
        stable_seconds: float = 3.0,
        poll_interval: float = 0.5,
    ) -> None:
        self._url = url
        self._user_data_dir = user_data_dir
        self._channel = channel or None
        self._headless = headless
        self._response_timeout = response_timeout
        self._page_load_timeout = page_load_timeout
        self._stable_seconds = stable_seconds
        self._poll_interval = poll_interval

        self._lock = asyncio.Lock()
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None

    async def ask(self, prompt: str) -> str:
        async with self._lock:
            page = await self._ensure_page()
            try:
                return await self._ask_on_page(page, prompt)
            except PlaywrightTimeoutError as exc:
                raise LLMUnavailableError(
                    "ChatGPT page did not become ready. It may need a login or a human "
                    "verification step in the open browser window."
                ) from exc
            except PlaywrightError as exc:
                # Browser/page was closed or crashed: drop it so the next request relaunches.
                await self._reset()
                raise LLMClientError(f"Browser error: {exc.message}") from exc

    async def close(self) -> None:
        async with self._lock:
            await self._reset()

    async def _ensure_page(self) -> Page:
        if self._page and not self._page.is_closed():
            return self._page
        await self._reset()
        try:
            self._user_data_dir.mkdir(parents=True, exist_ok=True)
            self._playwright = await async_playwright().start()
            self._context = await self._playwright.chromium.launch_persistent_context(
                str(self._user_data_dir),
                channel=self._channel,
                headless=self._headless,
                viewport={"width": 1280, "height": 800},
            )
            pages = self._context.pages
            self._page = pages[0] if pages else await self._context.new_page()
        except PlaywrightError as exc:
            await self._reset()
            raise LLMUnavailableError(f"Could not launch browser: {exc.message}") from exc
        logger.info("Launched browser for %s (profile %s)", self._url, self._user_data_dir)
        return self._page

    async def _ask_on_page(self, page: Page, prompt: str) -> str:
        load_ms = self._page_load_timeout * 1000
        await page.goto(self._url, wait_until="domcontentloaded", timeout=load_ms)

        composer = page.locator(sel.COMPOSER).first
        await composer.wait_for(state="visible", timeout=load_ms)
        before = await self._read_last_reply(page)

        await composer.click()
        await composer.fill(prompt)
        await composer.press("Enter")

        return await self._wait_for_reply(page, before_count=before["count"])

    async def _wait_for_reply(self, page: Page, *, before_count: int) -> str:
        deadline = time.monotonic() + self._response_timeout
        last_text = ""
        stable_since = time.monotonic()

        while time.monotonic() < deadline:
            await asyncio.sleep(self._poll_interval)
            reply = await self._read_last_reply(page)
            if reply["count"] <= before_count or not reply["text"]:
                continue

            if reply["text"] != last_text:
                last_text = reply["text"]
                stable_since = time.monotonic()

            if reply["complete"] and not reply["busy"]:
                return last_text
            # Fallback for layouts without a completion marker: text stopped changing.
            if not reply["busy"] and time.monotonic() - stable_since >= self._stable_seconds:
                return last_text

        if last_text:
            raise LLMTimeoutError(
                f"ChatGPT reply did not finish within {self._response_timeout:.0f}s "
                f"(partial reply was {len(last_text)} chars)"
            )
        raise LLMTimeoutError(f"No reply from ChatGPT within {self._response_timeout:.0f}s")

    async def _read_last_reply(self, page: Page) -> dict:
        return await page.evaluate(
            _READ_LAST_REPLY_JS,
            [sel.ASSISTANT_MESSAGE, sel.ASSISTANT_CONTENT, sel.MESSAGE_COMPLETE_ATTR],
        )

    async def _reset(self) -> None:
        for closer in (self._context, self._playwright):
            if closer is None:
                continue
            try:
                await (closer.close() if closer is self._context else closer.stop())
            except Exception:  # noqa: BLE001 - best-effort cleanup
                logger.debug("Ignoring error while closing browser", exc_info=True)
        self._playwright = self._context = self._page = None
