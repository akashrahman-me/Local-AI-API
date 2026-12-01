---
name: add-feature
description: Add a new API feature/endpoint/resource to LocalAIAPI following its layered architecture (schema, service, endpoint, router registration, test). Use whenever the user asks to add an endpoint, route, resource, or feature to this FastAPI app.
---

# Add a feature to LocalAIAPI

The layer rules live in `AGENTS.md`. Follow them. Replace `<x>` with the resource name (snake_case), `<X>` with PascalCase.

## 1. Schema: `app/schemas/<x>.py`

```python
from pydantic import BaseModel


class <X>Request(BaseModel):   # only if the endpoint takes a body
    ...


class <X>Response(BaseModel):
    ...
```

## 2. Service: `app/services/<x>_service.py`

```python
from app.schemas.<x> import <X>Response


class <X>Service:
    def do_thing(self, ...) -> <X>Response:
        ...


def get_<x>_service() -> <X>Service:
    return <X>Service()
```

Keep FastAPI out of services. If the service needs config, pass `get_settings()` in through the provider. If it needs the LLM, take an `LLMClient` in `__init__` and inject it with `Depends(get_llm_client)` from `app.core.dependencies` (see `services/completion_service.py`). Endpoints that call the LLM should be `async def`.

## 3. Endpoint: `app/api/v1/endpoints/<x>.py`

```python
from typing import Annotated

from fastapi import APIRouter, Depends

from app.schemas.<x> import <X>Response
from app.services.<x>_service import <X>Service, get_<x>_service

router = APIRouter(prefix="/<x>", tags=["<x>"])


@router.get("", response_model=<X>Response)
def get_<x>(service: Annotated[<X>Service, Depends(get_<x>_service)]) -> <X>Response:
    return service.do_thing()
```

Use `async def` only when the service call is actually async.

## 4. Register: `app/api/v1/router.py`

```python
from app.api.v1.endpoints import hello, <x>

api_router.include_router(<x>.router)
```

## 5. Test: `tests/test_<x>.py`

```python
def test_<x>(client):
    response = client.get("/api/v1/<x>")
    assert response.status_code == 200
```

To replace the service in a test:

```python
from app.services.<x>_service import get_<x>_service

client.app.dependency_overrides[get_<x>_service] = lambda: FakeService()
```

## 6. Verify

```bash
uv run pytest
uv run ruff check . --fix
uv run ruff format .
```

If you introduced a new layer (repositories, db, clients) or a new setting, update `AGENTS.md` and `.env.example`.
