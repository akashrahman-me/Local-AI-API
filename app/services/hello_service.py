from app.schemas.hello import HelloResponse


class HelloService:
    """Business logic lives in services; routes stay thin."""

    def greet(self) -> HelloResponse:
        return HelloResponse(message="Hello World")


def get_hello_service() -> HelloService:
    return HelloService()
