from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.schemas.openai import ModelCard, ModelList

router = APIRouter(prefix="/models", tags=["openai"])


@router.get("", response_model=ModelList)
def list_models(settings: Annotated[Settings, Depends(get_settings)]) -> ModelList:
    return ModelList(
        data=[ModelCard(id=settings.openai_model_id, context_length=settings.openai_context_window)]
    )
