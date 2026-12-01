from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse


class AppError(Exception):
    """Base for domain errors. Each subclass maps to one HTTP status."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class LLMClientError(AppError):
    """The upstream LLM provider failed."""

    status_code = status.HTTP_502_BAD_GATEWAY


class LLMUnavailableError(LLMClientError):
    """The provider can't be reached or isn't ready (e.g. needs login)."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE


class LLMTimeoutError(LLMClientError):
    """The provider didn't answer in time."""

    status_code = status.HTTP_504_GATEWAY_TIMEOUT


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": type(exc).__name__, "detail": exc.message},
        )
