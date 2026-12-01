from typing import Annotated

from fastapi import APIRouter, Depends

from app.schemas.hello import HelloResponse
from app.services.hello_service import HelloService, get_hello_service

router = APIRouter(prefix="/hello", tags=["hello"])


@router.get("", response_model=HelloResponse)
def say_hello(service: Annotated[HelloService, Depends(get_hello_service)]) -> HelloResponse:
    return service.greet()
