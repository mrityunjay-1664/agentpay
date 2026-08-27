"""
Integration tests for the /health endpoint.
"""
import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.main import create_app


@pytest.fixture
def app() -> FastAPI:
    return create_app()


@pytest.fixture
async def client(app: FastAPI):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.mark.asyncio
async def test_health_endpoint(client):
    """Test basic health endpoint returns 200 with expected structure."""
    response = await client.get("/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "AgentPay"
    assert "version" in data
    assert "environment" in data


@pytest.mark.asyncio
async def test_health_ready_endpoint(client):
    """Test readiness check endpoint."""
    response = await client.get("/health/ready")

    # Should return 200 or 503 depending on Redis availability
    assert response.status_code in (200, 503)
    data = response.json()
    assert data["status"] in ("ready", "not_ready")
    assert "checks" in data
    assert "redis" in data["checks"]


@pytest.mark.asyncio
async def test_health_live_endpoint(client):
    """Test liveness check endpoint."""
    response = await client.get("/health/live")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "alive"


@pytest.mark.asyncio
async def test_health_endpoint_headers(client):
    """Test that health endpoints return proper headers."""
    response = await client.get("/health")

    assert response.status_code == 200
    # Should have content-type JSON
    assert "application/json" in response.headers.get("content-type", "")