from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse


class AppError(Exception):
    """Base for domain errors. Each subclass maps to one HTTP status."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_type: str = "server_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def to_payload(self) -> dict:
        """OpenAI-style error body, so OpenAI clients (e.g. Continue) can show it."""
        return {
            "error": {
                "message": self.message,
                "type": self.error_type,
                "code": type(self).__name__,
            }
        }


class InvalidRequestError(AppError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_type = "invalid_request_error"


class ConversationNotFoundError(AppError):
    """The conversation to continue doesn't exist (anymore)."""

    status_code = status.HTTP_404_NOT_FOUND
    error_type = "not_found_error"


class LLMClientError(AppError):
    """The upstream LLM provider failed."""

    status_code = status.HTTP_502_BAD_GATEWAY
    error_type = "upstream_error"


class LLMUnavailableError(LLMClientError):
    """The provider can't be reached or isn't ready (e.g. needs login)."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_type = "service_unavailable"


class LLMTimeoutError(LLMClientError):
    """The provider didn't answer in time."""

    status_code = status.HTTP_504_GATEWAY_TIMEOUT
    error_type = "timeout"


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
