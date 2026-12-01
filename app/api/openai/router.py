"""OpenAI-compatible API, mounted at settings.openai_prefix (default /v1).

Point any OpenAI client (Continue, the openai SDK, ...) at http://<host>:<port>/v1.
"""

from fastapi import APIRouter

from app.api.openai.endpoints import chat_completions, models

openai_router = APIRouter()
openai_router.include_router(models.router)
openai_router.include_router(chat_completions.router)
