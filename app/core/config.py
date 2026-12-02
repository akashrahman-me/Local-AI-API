from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, loaded from environment variables or a .env file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "LocalAIAPI"
    app_version: str = "0.1.0"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    # OpenAI-compatible API (for Continue and other OpenAI clients)
    openai_prefix: str = "/v1"
    openai_model_id: str = "chatgpt-web"
    # Context window advertised in GET /models. Agents such as Nanobrowser size their history
    # by it, and assume a small window for an unknown local model.
    openai_context_window: int = 128_000

    # Conversation sessions: OpenAI message history -> live ChatGPT chat
    conversation_store_size: int = 1000
    conversation_ttl_seconds: float = 6 * 3600

    # ChatGPT web client (Playwright)
    chatgpt_url: str = "https://chatgpt.com/"
    browser_user_data_dir: Path = Path(".browser-data/chatgpt")
    browser_channel: str = "chrome"  # installed Google Chrome; empty = Playwright's Chromium
    browser_headless: bool = False
    # New random Chrome user-agent on every browser launch (default: Chrome's own).
    browser_random_user_agent: bool = False
    chatgpt_max_tabs: int = 5  # open conversations kept alive (one tab each)
    chatgpt_page_load_timeout: float = 30.0
    chatgpt_response_timeout: float = 180.0
    chatgpt_stream_start_timeout: float = 20.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
