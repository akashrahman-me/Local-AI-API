from typing import Annotated

from fastapi import Depends

from app.clients.base import LLMClient
from app.core.dependencies import get_llm_client
from app.schemas.chat import ChatRequest, ChatResponse


class ChatService:
    def __init__(self, client: LLMClient) -> None:
        self._client = client

    async def ask(self, request: ChatRequest) -> ChatResponse:
        answer = await self._client.ask(request.prompt.strip())
        return ChatResponse(answer=answer, provider=self._client.name)


def get_chat_service(client: Annotated[LLMClient, Depends(get_llm_client)]) -> ChatService:
    return ChatService(client)
