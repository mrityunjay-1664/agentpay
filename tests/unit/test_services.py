"""Unit tests for services."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.redis_service import RedisService
from app.services.selector_registry import SelectorRegistry, MerchantSelectors
from app.services.cache_service import CacheService
from app.models.product import Product, ProductSource, ProductSearchResult
from app.models.session import AgentSession


class TestRedisService:
    """Tests for Redis service."""

    @pytest.fixture
    def mock_redis(self):
        """Create a mock Redis client."""
        mock = AsyncMock()
        mock.set = AsyncMock(return_value=True)
        mock.get = AsyncMock(return_value=None)
        mock.delete = AsyncMock(return_value=1)
        mock.exists = AsyncMock(return_value=0)
        mock.expire = AsyncMock(return_value=True)
        mock.incr = AsyncMock(return_value=1)
        mock.publish = AsyncMock(return_value=1)
        mock.eval = AsyncMock(return_value=1)
        mock.incrby = AsyncMock(return_value=10)
        return mock

    @pytest.fixture
    def redis_service(self, mock_redis):
        """Create Redis service with mock client."""
        with patch("app.services.redis_service.get_redis_client", return_value=mock_redis):
            service = RedisService()
            service._client = mock_redis
            return service

    @pytest.mark.asyncio
    async def test_save_session(self, redis_service, mock_redis):
        """Test saving session to Redis."""
        session = AgentSession(user_id="user123")
        result = await redis_service.save_session(session)
        assert result is True
        mock_redis.set.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_session(self, redis_service, mock_redis):
        """Test getting session from Redis."""
        session = AgentSession(user_id="user123")
        mock_redis.get.return_value = session.model_dump_json()
        result = await redis_service.get_session(str(session.session_id))
        assert result is not None
        assert result.user_id == "user123"

    @pytest.mark.asyncio
    async def test_check_rate_limit(self, redis_service, mock_redis):
        """Test rate limit checking."""
        mock_redis.zremrangebyscore = AsyncMock(return_value=0)
        mock_redis.zcard = AsyncMock(return_value=5)
        mock_redis.zadd = AsyncMock(return_value=1)
        mock_redis.expire = AsyncMock(return_value=True)
        allowed, remaining = await redis_service.check_rate_limit("test_client", 10)
        assert allowed is True
        assert remaining == 4  # 10 - 5 - 1 (current request)

    @pytest.mark.asyncio
    async def test_rate_limit_exceeded(self, redis_service, mock_redis):
        """Test rate limit exceeded."""
        mock_redis.zremrangebyscore = AsyncMock(return_value=0)
        mock_redis.zcard = AsyncMock(return_value=10)  # At limit
        allowed, remaining = await redis_service.check_rate_limit("test_client", 10)
        assert allowed is False
        assert remaining == 0


class TestSelectorRegistry:
    """Tests for selector registry."""

    @pytest.fixture
    def registry(self, tmp_path):
        """Create registry with temp directory."""
        # Create test selector files
        (tmp_path / "amazon.yaml").write_text("""
merchant: "amazon"
base_url: "https://www.amazon.in"
selectors:
  search_results: "[data-component-type='s-search-result']"
  product_title: "h2 a span"
  product_price: ".a-price-whole"
rate_limit:
  requests_per_minute: 30
""")
        (tmp_path / "generic.yaml").write_text("""
merchant: "generic"
base_url: ""
selectors:
  search_results: ".product"
rate_limit:
  requests_per_minute: 60
""")

        with patch("app.services.selector_registry.get_settings") as mock_settings:
            mock_settings.return_value.selector_registry_path = str(tmp_path)
            registry = SelectorRegistry(str(tmp_path))
            registry.load()
            return registry

    def test_load_selectors(self, registry):
        """Test loading selectors from YAML."""
        amazon = registry.get("amazon")
        assert amazon is not None
        assert amazon.merchant == "amazon"
        assert amazon.base_url == "https://www.amazon.in"

    def test_get_or_default(self, registry):
        """Test fallback to generic."""
        generic = registry.get_or_default("unknown")
        assert generic.merchant == "generic"

    def test_list_merchants(self, registry):
        """Test listing merchants."""
        merchants = registry.list_merchants()
        assert "amazon" in merchants
        assert "generic" in merchants


class TestCacheService:
    """Tests for cache service."""

    @pytest.fixture
    def mock_redis_service(self):
        """Create mock Redis service."""
        mock = AsyncMock()
        mock.set_cache = AsyncMock(return_value=True)
        mock.get_cache = AsyncMock(return_value=None)
        mock.delete_cache = AsyncMock(return_value=True)
        return mock

    @pytest.fixture
    def cache_service(self, mock_redis_service):
        """Create cache service with mock Redis."""
        with patch("app.services.cache_service.get_redis_service", return_value=mock_redis_service):
            return CacheService()

    @pytest.mark.asyncio
    async def test_cache_search_results(self, cache_service, mock_redis_service):
        """Test caching search results."""
        products = [
            Product(
                source=ProductSource.SCRAPER,
                merchant_id="amazon",
                merchant_product_id="B01234",
                name="iPhone 15",
                price=69999.00,
                url="https://amazon.in/dp/B01234",
            )
        ]
        result = await cache_service.cache_search_results("iPhone", "amazon", products)
        assert result is True
        mock_redis_service.set_cache.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_cached_search_results(self, cache_service, mock_redis_service):
        """Test getting cached search results."""
        search_result = ProductSearchResult(
            query="iPhone",
            products=[],
            total_found=0,
            search_time_ms=0,
            source=ProductSource.CACHE,
            merchant_id="amazon",
        )
        mock_redis_service.get_cache.return_value = search_result
        result = await cache_service.get_cached_search_results("iPhone", "amazon")
        assert result is not None
        assert result.query == "iPhone"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])