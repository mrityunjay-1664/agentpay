"""Main FastAPI application."""

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.api.routes import chat_router, webhook_router, health_router
from app.api.middleware import APIKeyMiddleware, RateLimitMiddleware
from app.database import get_db_manager
from app.agents.scraper_agent import _scraper_agent, get_scraper_agent
from app.agents.merchant_agent import _merchant_agent, get_merchant_agent
from app.services.auth import get_auth_service
from app.api.routes import auth as auth_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    settings = get_settings()

    # Initialize Redis via database manager
    db_manager = get_db_manager()

    # Initialize scraper agent
    if settings.enable_playwright:
        global _scraper_agent
        _scraper_agent = await get_scraper_agent()

    # Initialize merchant agent
    global _merchant_agent
    _merchant_agent = get_merchant_agent()

    # Initialize auth service
    global _auth_service
    _auth_service = get_auth_service()

    yield

    # Cleanup
    if _scraper_agent:
        await _scraper_agent.close()
    await _merchant_agent.close_all()
    await db_manager.close()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Autonomous Intent-to-Checkout Commerce Agent",
        docs_url="/docs" if settings.is_development else None,
        redoc_url="/redoc" if settings.is_development else None,
        lifespan=lifespan,
    )

    # CORS - never allow wildcard with credentials
    allowed_origins = settings.allowed_origins
    allow_credentials = True
    if allowed_origins == ["*"]:
        # Can't use credentials with wildcard - disable credentials
        allow_credentials = False

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Rate limiting - always enabled (configurable via settings)
    app.add_middleware(RateLimitMiddleware, requests_per_minute=settings.scraper_rate_limit_rpm)

    # API key auth (if configured)
    api_keys = [k.strip() for k in settings.api_keys.split(",")] if getattr(settings, 'api_keys', '') else []
    if api_keys:
        app.add_middleware(APIKeyMiddleware, api_keys=api_keys)

    # Include routers
    app.include_router(health_router)
    app.include_router(chat_router)
    app.include_router(webhook_router)

    # Root endpoint
    @app.get("/")
    async def root() -> dict[str, Any]:
        return {
            "service": settings.app_name,
            "version": settings.app_version,
            "status": "running",
            "docs": "/docs" if settings.is_development else "disabled",
        }

    return app


# Create app instance
app = create_app()


if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
        log_level=settings.log_level.lower(),
    )