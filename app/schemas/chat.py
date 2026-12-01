from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=20_000, examples=["What is FastAPI?"])


class ChatResponse(BaseModel):
    answer: str
    provider: str
