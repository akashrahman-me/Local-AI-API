from fastapi import Request

from app.clients.base import LLMClient


def get_llm_client(request: Request) -> LLMClient:
    """The app-wide LLM client created in create_app()'s lifespan."""
    return request.app.state.llm_client
