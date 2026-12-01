from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.schemas.openai import ChatCompletionRequest, ChatCompletionResponse
from app.services.completion_service import ChatCompletionService, get_completion_service

router = APIRouter(prefix="/chat/completions", tags=["openai"])


@router.post("", response_model=ChatCompletionResponse)
async def create_chat_completion(
    body: ChatCompletionRequest,
    service: Annotated[ChatCompletionService, Depends(get_completion_service)],
) -> ChatCompletionResponse | StreamingResponse:
    if body.stream:
        events = await service.stream(body)
        return StreamingResponse(
            events,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    return await service.complete(body)
