"""Rate limiting middleware with sliding window."""

import time
from fastapi import HTTPException, Request, status
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings
from app.services.redis_service import get_redis_service


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Middleware for rate limiting requests using sliding window."""

    def __init__(
        self,
        app,
        requests_per_minute: int = 60,
        exempt_paths: list[str] | None = None,
    ):
        super().__init__(app)
        self._settings = get_settings()
        self._requests_per_minute = requests_per_minute
        self._exempt_paths = exempt_paths or ["/health", "/webhook", "/docs", "/openapi.json"]

    async def dispatch(self, request: Request, call_next):
        # Skip rate limiting for exempt paths
        if any(request.url.path.startswith(path) for path in self._exempt_paths):
            return await call_next(request)

        # Skip in development
        if self._settings.is_development:
            return await call_next(request)

        # Get client identifier (IP + user agent)
        client_ip = request.client.host if request.client else "unknown"
        user_agent = request.headers.get("user-agent", "")[:50]
        identifier = f"{client_ip}:{user_agent}"

        # Check rate limit using sliding window
        redis_service = get_redis_service()
        allowed, remaining = await redis_service.check_rate_limit(
            identifier,
            self._requests_per_minute,
            window_seconds=60,
        )

        # Get reset time for Retry-After header
        reset_time = await redis_service.get_rate_limit_reset_time(identifier, 60)
        retry_after = max(1, int(reset_time - time.time())) if reset_time else 60

        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded",
                headers={
                    "X-RateLimit-Limit": str(self._requests_per_minute),
                    "X-RateLimit-Remaining": str(remaining),
                    "X-RateLimit-Reset": str(reset_time) if reset_time else "",
                    "Retry-After": str(retry_after),
                },
            )

        response = await call_next(request)

        # Add rate limit headers
        response.headers["X-RateLimit-Limit"] = str(self._requests_per_minute)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        if reset_time:
            response.headers["X-RateLimit-Reset"] = str(reset_time)

        return response