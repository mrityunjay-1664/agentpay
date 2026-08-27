"""Health check routes."""

from typing import Any

from fastapi import APIRouter, Depends

from app.config import get_settings
from app.database import get_redis_client


router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
async def health_check() -> dict[str, Any]:
    """Basic health check."""
    settings = get_settings()
    return {
        "status": "healthy",
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
    }


@router.get("/ready")
async def readiness_check(redis=Depends(get_redis_client)) -> dict[str, Any]:
    """Readiness check - verifies dependencies."""
    checks = {}

    # Check Redis
    try:
        await redis.ping()
        checks["redis"] = "healthy"
    except Exception as e:
        checks["redis"] = f"unhealthy: {e}"

    all_healthy = all(v == "healthy" for v in checks.values())

    return {
        "status": "ready" if all_healthy else "not_ready",
        "checks": checks,
    }


@router.get("/live")
async def liveness_check() -> dict[str, str]:
    """Liveness check - always returns healthy if process is running."""
    return {"status": "alive"}