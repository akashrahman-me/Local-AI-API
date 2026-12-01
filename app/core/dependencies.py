from typing import TYPE_CHECKING

from fastapi import Request

from app.clients.base import LLMClient

if TYPE_CHECKING:
    from app.services.conversation_store import ConversationStore


def get_llm_client(request: Request) -> LLMClient:
    """The app-wide LLM client created in create_app()'s lifespan."""
    return request.app.state.llm_client


def get_conversation_store(request: Request) -> "ConversationStore":
    """The app-wide conversation store created in create_app()'s lifespan."""
    return request.app.state.conversation_store
