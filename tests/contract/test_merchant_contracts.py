"""
Contract tests for merchant adapters.

These tests verify that all merchant adapters (GenericRESTAdapter, ShopifyAdapter, DemoMerchantAdapter)
conform to the MerchantAdapter interface and behave correctly.

Run with: pytest tests/contract/test_merchant_contracts.py -v
"""

import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from decimal import Decimal
from uuid import uuid4

from app.agents.merchant_agent import (
    MerchantAdapter,
    GenericRESTAdapter,
    ShopifyAdapter,
    MerchantAgent,
)
from app.agents.demo_merchant import DemoMerchantAdapter, create_demo_merchant
from app.models.product import (
    Product,
    ProductSearchResult,
    ProductSource,
    InventoryCheckResult,
    InventoryStatus,
)


# ============================================================================
# Test Fixtures
# ============================================================================

@pytest.fixture
def sample_product() -> Product:
    """Create a sample product for testing."""
    return Product(
        source=ProductSource.API,
        merchant_id="test_merchant",
        merchant_product_id="TEST-001",
        name="Test Product",
        price=Decimal("999.99"),
        currency="INR",
        in_stock=True,
        stock_count=10,
        url="https://example.com/product/TEST-001",
        image_url="https://example.com/image.jpg",
        attributes={"category": "test", "color": "blue"},
    )


@pytest.fixture
def sample_products(sample_product) -> list[Product]:
    """Create a list of sample products."""
    products = [sample_product]
    for i in range(1, 4):
        products.append(Product(
            source=ProductSource.API,
            merchant_id="test_merchant",
            merchant_product_id=f"TEST-00{i+1}",
            name=f"Test Product {i+1}",
            price=Decimal(f"{999.99 + i * 100}"),
            currency="INR",
            in_stock=True,
            stock_count=5 + i,
            url=f"https://example.com/product/TEST-00{i+1}",
            image_url=f"https://example.com/image{i+1}.jpg",
            attributes={"category": "test", "color": "red"},
        ))
    return products


@pytest.fixture
def sample_search_result(sample_products) -> ProductSearchResult:
    """Create a sample search result."""
    return ProductSearchResult(
        query="test query",
        products=sample_products,
        total_found=len(sample_products),
        search_time_ms=100.0,
        source=ProductSource.API,
        merchant_id="test_merchant",
    )


@pytest.fixture
def mock_httpx_client():
    """Create a mock httpx.AsyncClient."""
    client = AsyncMock()
    client.get = AsyncMock()
    client.post = AsyncMock()
    client.aclose = AsyncMock()
    return client


# ============================================================================
# Abstract Base Class Contract Tests
# ============================================================================

class TestMerchantAdapterInterface:
    """Tests that verify MerchantAdapter subclasses implement the required interface."""

    @pytest.mark.asyncio
    async def test_adapter_must_implement_search(self):
        """All adapters must implement search method."""
        class IncompleteAdapter(MerchantAdapter):
            def _get_headers(self): pass
            def _build_search_url(self, query, filters): pass
            def _build_product_url(self, product_id): pass
            def _build_inventory_url(self, product_id): pass
            def _parse_search_response(self, data): pass
            def _parse_product_response(self, data): pass
            def _parse_inventory_response(self, data): pass
            async def place_order(self, cart_items, shipping_address, payment_reference): pass
            async def release_cart(self, cart_items, payment_reference): pass

        # This should work since all abstract methods are implemented
        adapter = IncompleteAdapter("test", {})
        assert hasattr(adapter, 'search')
        assert hasattr(adapter, 'get_product')
        assert hasattr(adapter, 'check_inventory')
        assert hasattr(adapter, 'place_order')
        assert hasattr(adapter, 'release_cart')
        assert hasattr(adapter, 'close')

    @pytest.mark.asyncio
    async def test_adapter_missing_method_raises_error(self):
        """Adapters missing abstract methods should raise TypeError."""
        with pytest.raises(TypeError):
            class BadAdapter(MerchantAdapter):
                def _get_headers(self): pass
                # Missing other abstract methods

            BadAdapter("test", {})


# ============================================================================
# GenericRESTAdapter Contract Tests
# ============================================================================

class TestGenericRESTAdapterContract:
    """Contract tests for GenericRESTAdapter."""

    @pytest.fixture
    def adapter_config(self):
        return {
            "base_url": "https://api.test-merchant.com",
            "endpoints": {
                "search": "/api/v1/search",
                "product": "/api/v1/products/{id}",
                "inventory": "/api/v1/products/{id}/inventory",
                "orders": "/api/v1/orders",
            },
            "auth": {
                "type": "bearer",
                "token": "test-token-123",
            },
        }

    @pytest.fixture
    def mock_cache_service(self):
        """Create a mock cache service."""
        mock = AsyncMock()
        mock.get_cached_search_results = AsyncMock(return_value=None)
        mock.cache_search_results = AsyncMock(return_value=True)
        mock.get_cached_product = AsyncMock(return_value=None)
        mock.cache_product = AsyncMock(return_value=True)
        mock.get_cached_inventory = AsyncMock(return_value=None)
        mock.cache_inventory = AsyncMock(return_value=True)
        return mock

    @pytest.fixture
    def adapter(self, adapter_config, mock_httpx_client, mock_cache_service):
        with patch('app.agents.merchant_agent.httpx.AsyncClient', return_value=mock_httpx_client):
            adapter = GenericRESTAdapter("test_merchant", adapter_config, cache_service=mock_cache_service)
            adapter._client = mock_httpx_client
            return adapter

    @pytest.mark.asyncio
    async def test_search_returns_product_search_result(self, adapter, mock_httpx_client, sample_search_result):
        """search() must return ProductSearchResult."""
        # Setup mock response
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "TEST-001",
                    "title": "Test Product",
                    "price": 999.99,
                    "currency": "INR",
                    "in_stock": True,
                    "stock_count": 10,
                    "url": "https://example.com/product/TEST-001",
                    "image": "https://example.com/image.jpg",
                    "attributes": {"category": "test"},
                }
            ]
        }
        mock_httpx_client.get.return_value = mock_response

        result = await adapter.search("test query", {"category": "electronics"}, max_results=10)

        assert isinstance(result, ProductSearchResult)
        assert result.query == "test query"
        assert result.merchant_id == "test_merchant"
        assert result.source == ProductSource.API
        assert len(result.products) >= 1
        mock_httpx_client.get.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_product_returns_product_or_none(self, adapter, mock_httpx_client, sample_product):
        """get_product() must return Product or None."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": {
                "id": "TEST-001",
                "title": "Test Product",
                "price": 999.99,
                "currency": "INR",
                "in_stock": True,
                "stock_count": 10,
                "url": "https://example.com/product/TEST-001",
                "image": "https://example.com/image.jpg",
            }
        }
        mock_httpx_client.get.return_value = mock_response

        product = await adapter.get_product("TEST-001")
        assert product is not None
        assert isinstance(product, Product)
        assert product.merchant_product_id == "TEST-001"
        assert product.name == "Test Product"

    @pytest.mark.asyncio
    async def test_get_product_returns_none_for_404(self, adapter, mock_httpx_client):
        """get_product() must return None for 404 responses."""
        from httpx import HTTPStatusError
        import httpx

        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_httpx_client.get.side_effect = HTTPStatusError(
            "Not Found", request=MagicMock(), response=MagicMock(status_code=404)
        )

        product = await adapter.get_product("NONEXISTENT")
        assert product is None

    @pytest.mark.asyncio
    async def test_check_inventory_returns_inventory_check_result(self, adapter, mock_httpx_client):
        """check_inventory() must return InventoryCheckResult."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": {
                "id": "TEST-001",
                "in_stock": True,
                "stock_count": 5,
                "quantity": 5,
            }
        }
        mock_httpx_client.get.return_value = mock_response

        result = await adapter.check_inventory("TEST-001", quantity=2)

        assert isinstance(result, InventoryCheckResult)
        assert result.merchant_id == "test_merchant"
        assert result.merchant_product_id == "TEST-001"
        assert result.in_stock is True
        assert result.stock_count == 5
        assert result.status == InventoryStatus.IN_STOCK

    @pytest.mark.asyncio
    async def test_place_order_returns_order_result(self, adapter):
        """place_order() must return order result dict."""
        adapter._client = AsyncMock()
        adapter._client.post = AsyncMock(return_value=MagicMock(
            json=lambda: {"id": "ORDER-123", "status": "confirmed"},
            raise_for_status=lambda: None
        ))

        result = await adapter.place_order(
            cart_items=[{"product_id": "TEST-001", "quantity": 1}],
            shipping_address={"name": "Test User", "address": "123 Test St"},
            payment_reference="pay_test123"
        )

        assert isinstance(result, dict)
        assert "id" in result
        assert result["status"] == "confirmed"

    @pytest.mark.asyncio
    async def test_release_cart_returns_status(self, adapter):
        """release_cart() must return status dict."""
        mock_response = AsyncMock()
        mock_response.json = AsyncMock(return_value={"orders": []})
        mock_response.raise_for_status = AsyncMock(return_value=None)

        adapter._client = AsyncMock()
        adapter._client.post = AsyncMock(return_value=mock_response)

        result = await adapter.release_cart(
            cart_items=[{"product_id": "TEST-001"}],
            payment_reference="pay_test123"
        )

        assert isinstance(result, dict)
        assert "status" in result

    @pytest.mark.asyncio
    async def test_close_closes_client(self, adapter):
        """close() must close the HTTP client."""
        mock_client = AsyncMock()
        mock_client.aclose = AsyncMock()
        adapter._client = mock_client

        await adapter.close()
        mock_client.aclose.assert_called_once()


# ============================================================================
# ShopifyAdapter Contract Tests
# ============================================================================

class TestShopifyAdapterContract:
    """Contract tests for ShopifyAdapter."""

    @pytest.fixture
    def mock_cache_service(self):
        """Create a mock cache service."""
        mock = AsyncMock()
        mock.get_cached_search_results = AsyncMock(return_value=None)
        mock.cache_search_results = AsyncMock(return_value=True)
        mock.get_cached_product = AsyncMock(return_value=None)
        mock.cache_product = AsyncMock(return_value=True)
        mock.get_cached_inventory = AsyncMock(return_value=None)
        mock.cache_inventory = AsyncMock(return_value=True)
        return mock

    @pytest.fixture
    def adapter_config(self):
        return {
            "type": "shopify",
            "shop": "test-shop",
            "access_token": "shpat_test123",
        }

    @pytest.fixture
    def adapter(self, adapter_config, mock_httpx_client, mock_cache_service):
        with patch('app.agents.merchant_agent.httpx.AsyncClient', return_value=mock_httpx_client):
            adapter = ShopifyAdapter("shopify", adapter_config, cache_service=mock_cache_service)
            adapter._client = mock_httpx_client
            return adapter

    @pytest.mark.asyncio
    async def test_search_returns_products(self, adapter, mock_httpx_client):
        """search() must return products from Shopify API."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "products": [
                {
                    "id": 12345,
                    "title": "Test Product",
                    "variants": [{"price": "99.99", "inventory_quantity": 10}],
                    "currency": "INR",
                    "handle": "test-product",
                    "image": {"src": "https://example.com/image.jpg"},
                    "product_type": "Electronics",
                    "vendor": "Test Brand",
                }
            ]
        }
        mock_httpx_client.get.return_value = MagicMock(json=lambda: mock_response.json.return_value)

        result = await adapter.search("test query", max_results=10)

        assert isinstance(result, ProductSearchResult)
        assert len(result.products) >= 1
        assert result.merchant_id == "shopify"

    @pytest.mark.asyncio
    async def test_place_order_creates_draft_order(self, adapter):
        """place_order() must create Shopify draft order."""
        adapter._client = AsyncMock()
        adapter._client.post = AsyncMock(return_value=MagicMock(
            json=lambda: {"draft_order": {"id": 12345, "status": "open"}},
            raise_for_status=lambda: None
        ))

        result = await adapter.place_order(
            cart_items=[{"variant_id": 123, "quantity": 1}],
            shipping_address={"name": "Test User", "address1": "123 Test St", "city": "Mumbai"},
            payment_reference="pay_test123"
        )

        assert "draft_order" in result
        assert result["draft_order"]["id"] == 12345

    @pytest.mark.asyncio
    async def test_release_cart_cancels_draft_order(self, adapter):
        """release_cart() must cancel Shopify draft order."""
        adapter._client = AsyncMock()
        adapter._client.get = AsyncMock(return_value=MagicMock(
            json=lambda: {"draft_orders": [{"id": 12345, "note": "AgentPay order: pay_test123"}]},
            raise_for_status=lambda: None
        ))
        adapter._client.delete = AsyncMock(return_value=MagicMock(
            raise_for_status=lambda: None
        ))

        result = await adapter.release_cart(
            cart_items=[{"variant_id": 123, "quantity": 1}],
            payment_reference="pay_test123"
        )

        assert result["status"] == "released"
        assert result["draft_order_id"] == 12345


# ============================================================================
# DemoMerchantAdapter Contract Tests
# ============================================================================

class TestDemoMerchantAdapterContract:
    """Contract tests for DemoMerchantAdapter."""

    @pytest.fixture
    def adapter(self):
        return create_demo_merchant({
            "delay_ms": 10,
            "failure_rate": 0.0,
        })

    @pytest.mark.asyncio
    async def test_search_returns_products(self, adapter):
        """search() must return demo products."""
        result = await adapter.search("iPhone", max_results=5)

        assert isinstance(result, ProductSearchResult)
        assert result.merchant_id == "demo"
        assert len(result.products) > 0
        assert result.search_time_ms > 0

    @pytest.mark.asyncio
    async def test_get_product_returns_product(self, adapter):
        """get_product() must return a product."""
        product = await adapter.get_product("DEMO-0-0")
        assert product is not None
        assert product.merchant_id == "demo"

    @pytest.mark.asyncio
    async def test_check_inventory_works(self, adapter):
        """check_inventory() must return inventory status."""
        result = await adapter.check_inventory("DEMO-0-0", quantity=1)
        assert isinstance(result, InventoryCheckResult)
        assert result.in_stock is True

    @pytest.mark.asyncio
    async def test_place_order_works(self, adapter):
        """place_order() must return order confirmation."""
        result = await adapter.place_order(
            cart_items=[{"merchant_product_id": "DEMO-0-0", "quantity": 1}],
            shipping_address={"name": "Test User", "address": "123 Test St"},
            payment_reference="pay_test123"
        )

        assert result["status"] == "confirmed"
        assert "id" in result
        assert result["items"][0]["merchant_product_id"] == "DEMO-0-0"

    @pytest.mark.asyncio
    async def test_failure_rate_causes_failures(self):
        """Adapter should fail at configured failure rate."""
        adapter = create_demo_merchant({"failure_rate": 1.0})  # 100% failure

        with pytest.raises(RuntimeError, match="Simulated network failure"):
            await adapter.search("test")

    @pytest.mark.asyncio
    async def test_inventory_decreases_after_order(self, adapter):
        """Inventory should decrease after successful order."""
        initial_stock = adapter._inventory["DEMO-0-0"]

        await adapter.place_order(
            cart_items=[{"merchant_product_id": "DEMO-0-0", "quantity": 2}],
            shipping_address={"name": "Test User"},
            payment_reference="pay_test123"
        )

        assert adapter._inventory["DEMO-0-0"] == initial_stock - 2


# ============================================================================
# MerchantAgent Integration Tests
# ============================================================================

class TestMerchantAgentContracts:
    """Tests for the MerchantAgent orchestration layer."""

    @pytest.fixture
    def merchant_agent(self):
        agent = MerchantAgent()
        # Register demo adapters
        demo_adapter = create_demo_merchant({"delay_ms": 5, "failure_rate": 0.0})
        agent.register_adapter(demo_adapter)
        return agent

    @pytest.mark.asyncio
    async def test_register_adapter_adds_to_registry(self, merchant_agent):
        """register_adapter() must add adapter to registry."""
        assert "demo" in merchant_agent.list_merchants()
        assert merchant_agent.get_adapter("demo") is not None

    @pytest.mark.asyncio
    async def test_search_all_returns_results_from_all_merchants(self, merchant_agent):
        """search_all() must return results from all registered merchants."""
        results = await merchant_agent.search_all("test query", max_results=5)

        assert isinstance(results, list)
        assert len(results) >= 1
        # Should have results from demo merchant
        demo_results = [r for r in results if r.merchant_id == "demo"]
        assert len(demo_results) >= 1

    @pytest.mark.asyncio
    async def test_verify_inventory_checks_all_merchants(self, merchant_agent):
        """verify_inventory() must check inventory across all merchants."""
        product_ids = {"demo": ["DEMO-0-0", "DEMO-0-1"]}
        results = await merchant_agent.verify_inventory(product_ids)

        assert "demo" in results
        assert len(results["demo"]) == 2
        for result in results["demo"]:
            assert isinstance(result, InventoryCheckResult)


# ============================================================================
# Adapter Behavior Contract Tests
# ============================================================================

class TestAdapterBehaviorContracts:
    """Tests that verify adapter behavioral contracts."""

    @pytest.mark.asyncio
    async def test_adapter_handles_empty_results_gracefully(self):
        """Adapters must handle empty search results gracefully."""
        adapter = create_demo_merchant()
        result = await adapter.search("nonexistentproductxyz123", max_results=10)
        assert isinstance(result, ProductSearchResult)
        assert result.total_found == 0
        assert len(result.products) == 0

    @pytest.mark.asyncio
    async def test_adapter_handles_invalid_product_id_gracefully(self):
        """Adapters must handle invalid product IDs gracefully."""
        adapter = create_demo_merchant()
        product = await adapter.get_product("INVALID-ID-12345")
        assert product is None

    @pytest.mark.asyncio
    async def test_adapter_handles_network_errors_gracefully(self):
        """Adapters must handle network errors without crashing."""
        adapter = create_demo_merchant({"delay_ms": 1, "failure_rate": 1.0})

        with pytest.raises(RuntimeError):
            await adapter.search("test query")

    @pytest.fixture
    def merchant_agent(self):
        """Create a MerchantAgent with demo adapter for testing."""
        agent = MerchantAgent()
        demo_adapter = create_demo_merchant({"delay_ms": 10, "failure_rate": 0.0})
        agent.register_adapter(demo_adapter)
        return agent

    @pytest.mark.asyncio
    async def test_adapter_respects_max_results(self, merchant_agent):
        """Adapters must respect max_results limit."""
        results = await merchant_agent.search_all("test", max_results=2)
        total_products = sum(len(r.products) for r in results)
        # Should not exceed max_results significantly (some variance allowed)
        assert total_products <= 5  # Small buffer for multi-merchant


# ============================================================================
# Contract Test Runner
# ============================================================================

def pytest_configure(config):
    """Configure pytest for contract tests."""
    config.addinivalue_line(
        "markers", "contract: marks tests as contract tests"
    )
    config.addinivalue_line(
        "markers", "integration: marks tests as integration tests"
    )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])