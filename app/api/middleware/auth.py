"""Authentication middleware."""

from fastapi import HTTPException, Request, status
from fastapi.security import APIKeyHeader
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings


class APIKeyMiddleware(BaseHTTPMiddleware):
    """Middleware to validate API keys for protected routes."""

    def __init__(self, app, api_keys: list[str] | None = None):
        super().__init__(app)
        self._settings = get_settings()
        self._api_keys = api_keys or []
        self._api_key_header = APIKeyHeader(name=self._settings.api_key_header, auto_error=False)

    async def dispatch(self, request: Request, call_next):
        # Skip auth for health checks and webhooks
        if request.url.path.startswith("/health") or request.url.path.startswith("/webhook"):
            return await call_next(request)

        # Skip auth in development if no keys configured
        if self._settings.is_development and not self._api_keys:
            return await call_next(request)

        # Get API key from header
        api_key = request.headers.get(self._settings.api_key_header)

        if not api_key or api_key not in self._api_keys:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing API key",
                headers={"WWW-Authenticate": "APIKey"},
            )

        return await call_next(request)


def get_api_key_header() -> str:
    """Get the API key header name."""
    return get_settings().api_key_header