from app.clients.base import LLMClient
from app.clients.chatgpt_web import ChatGPTWebClient
from app.core.config import Settings


def build_llm_client(settings: Settings) -> LLMClient:
    """Single place that decides which provider backs the API."""
    return ChatGPTWebClient(
        url=settings.chatgpt_url,
        user_data_dir=settings.browser_user_data_dir,
        channel=settings.browser_channel,
        headless=settings.browser_headless,
        response_timeout=settings.chatgpt_response_timeout,
        page_load_timeout=settings.chatgpt_page_load_timeout,
    )
