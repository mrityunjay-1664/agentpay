"""Merchant API agent for programmatic product access."""

import asyncio
from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential_jitter

from app.config import get_settings
from app.models.product import (
    InventoryCheckResult,
    InventoryStatus,
    Product,
    ProductSearchResult,
    ProductSource,
)
from app.services.cache_service import get_cache_service
from app.services.logging import get_logger

logger = get_logger(__name__)


class MerchantAdapter(ABC):
    """Abstract base class for merchant API adapters."""

    def __init__(
        self,
        merchant_id: str,
        config: dict[str, Any],
        cache_service: Any | None = None,
    ) -> None:
        self.merchant_id = merchant_id
        self.config = config
        self._settings = get_settings()
        self._cache = cache_service or get_cache_service()
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        """Get or create HTTP client."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._settings.merchant_api_timeout,
                headers=self._get_headers(),
            )
        return self._client

    @abstractmethod
    def _get_headers(self) -> dict[str, str]:
        """Get request headers for authentication."""
        pass

    @abstractmethod
    def _build_search_url(self, query: str, filters: dict[str, Any]) -> str:
        """Build search API URL."""
        pass

    @abstractmethod
    def _build_product_url(self, product_id: str) -> str:
        """Build product detail API URL."""
        pass

    @abstractmethod
    def _parse_search_response(self, data: dict[str, Any]) -> list[Product]:
        """Parse search response into Product list."""
        pass

    @abstractmethod
    def _parse_product_response(self, data: dict[str, Any]) -> Product:
        """Parse product detail response."""
        pass

    @abstractmethod
    def _parse_inventory_response(self, data: dict[str, Any]) -> InventoryCheckResult:
        """Parse inventory check response."""
        pass

    @retry(
        wait=wait_exponential_jitter(initial=1, max=10),
        stop=stop_after_attempt(3),
    )
    async def search(
        self,
        query: str,
        filters: dict[str, Any] | None = None,
        max_results: int = 20,
    ) -> ProductSearchResult:
        """Search for products via merchant API."""
        filters = filters or {}

        # Check cache first
        cached = await self._cache.get_cached_search_results(query, self.merchant_id)
        if cached:
            return cached

        url = self._build_search_url(query, filters)
        response = await self.client.get(url)
        response.raise_for_status()
        data = response.json()

        products = self._parse_search_response(data)
        products = products[:max_results]

        # Cache results
        if products:
            await self._cache.cache_search_results(query, self.merchant_id, products)

        return ProductSearchResult(
            query=query,
            products=products,
            total_found=len(products),
            search_time_ms=0.0,
            source=ProductSource.API,
            merchant_id=self.merchant_id,
        )

    @retry(
        wait=wait_exponential_jitter(initial=1, max=10),
        stop=stop_after_attempt(3),
    )
    async def get_product(self, product_id: str) -> Product | None:
        """Get product details via merchant API."""
        # Check cache first
        cached = await self._cache.get_cached_product(self.merchant_id, product_id)
        if cached:
            return cached

        url = self._build_product_url(product_id)
        try:
            response = await self.client.get(url)
            response.raise_for_status()
            data = response.json()
            product = self._parse_product_response(data)

            # Cache product
            await self._cache.cache_product(product)
            return product
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise

    @retry(
        wait=wait_exponential_jitter(initial=1, max=10),
        stop=stop_after_attempt(3),
    )
    async def check_inventory(
        self,
        product_id: str,
        quantity: int = 1,
    ) -> InventoryCheckResult:
        """Check inventory via merchant API."""
        # Check cache first
        cached = await self._cache.get_cached_inventory(self.merchant_id, product_id)
        if cached:
            return cached

        url = self._build_inventory_url(product_id)
        response = await self.client.get(url)
        response.raise_for_status()
        data = response.json()

        result = self._parse_inventory_response(data)

        # Cache inventory
        await self._cache.cache_inventory(
            self.merchant_id,
            product_id,
            result.in_stock,
            result.stock_count,
        )

        return result

    @abstractmethod
    def _build_inventory_url(self, product_id: str) -> str:
        """Build inventory check API URL."""
        pass

    @abstractmethod
    async def place_order(
        self,
        cart_items: list[dict[str, Any]],
        shipping_address: dict[str, Any],
        payment_reference: str,
    ) -> dict[str, Any]:
        """Place order via merchant API."""
        pass

    @abstractmethod
    async def release_cart(
        self,
        cart_items: list[dict[str, Any]],
        payment_reference: str,
    ) -> dict[str, Any]:
        """
        Release/reserve cart items when payment fails (saga compensation).
        Should cancel any held inventory or pending orders.
        """
        pass

    async def close(self) -> None:
        """Close HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None


class GenericRESTAdapter(MerchantAdapter):
    """Generic REST API adapter configured via OpenAPI spec or simple config."""

    def __init__(
        self,
        merchant_id: str,
        config: dict[str, Any],
        cache_service: Any | None = None,
    ) -> None:
        super().__init__(merchant_id, config, cache_service)

    def _get_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        auth = self.config.get("auth", {})
        if auth.get("type") == "bearer":
            headers["Authorization"] = f"Bearer {auth.get('token', '')}"
        elif auth.get("type") == "api_key":
            header_name = auth.get("header", "X-API-Key")
            headers[header_name] = auth.get("key", "")
        return headers

    def _build_search_url(self, query: str, filters: dict[str, Any]) -> str:
        base = self.config.get("base_url", "").rstrip("/")
        endpoint = self.config.get("endpoints", {}).get("search", "/products/search")
        params = {"q": query, **filters}
        query_string = "&".join(f"{k}={v}" for k, v in params.items())
        return f"{base}{endpoint}?{query_string}"

    def _build_product_url(self, product_id: str) -> str:
        base = self.config.get("base_url", "").rstrip("/")
        endpoint = self.config.get("endpoints", {}).get("product", "/products/{id}")
        return f"{base}{endpoint.format(id=product_id)}"

    def _build_inventory_url(self, product_id: str) -> str:
        base = self.config.get("base_url", "").rstrip("/")
        endpoint = self.config.get("endpoints", {}).get("inventory", "/products/{id}/inventory")
        return f"{base}{endpoint.format(id=product_id)}"

    def _parse_search_response(self, data: dict[str, Any]) -> list[Product]:
        products = []
        items = data.get("data") or data.get("products") or data.get("items") or []

        for item in items:
            try:
                product = Product(
                    source=ProductSource.API,
                    merchant_id=self.merchant_id,
                    merchant_product_id=str(item.get("id") or item.get("sku") or uuid4()),
                    name=item.get("name") or item.get("title") or "",
                    price=Decimal(str(item.get("price") or item.get("amount") or 0)),
                    currency=item.get("currency", "INR"),
                    in_stock=item.get("in_stock", True),
                    stock_count=item.get("stock_count"),
                    url=item.get("url") or item.get("permalink") or "",
                    image_url=item.get("image") or item.get("image_url"),
                    attributes=item.get("attributes", {}),
                )
                products.append(product)
            except Exception as e:
                logger.warning(f"Failed to parse product: {e}")
                continue

        return products

    def _parse_product_response(self, data: dict[str, Any]) -> Product:
        item = data.get("data") or data.get("product") or data
        return Product(
            source=ProductSource.API,
            merchant_id=self.merchant_id,
            merchant_product_id=str(item.get("id") or item.get("sku") or uuid4()),
            name=item.get("name") or item.get("title") or "",
            price=Decimal(str(item.get("price") or item.get("amount") or 0)),
            currency=item.get("currency", "INR"),
            in_stock=item.get("in_stock", True),
            stock_count=item.get("stock_count"),
            url=item.get("url") or item.get("permalink") or "",
            image_url=item.get("image") or item.get("image_url"),
            attributes=item.get("attributes", {}),
        )

    def _parse_inventory_response(self, data: dict[str, Any]) -> InventoryCheckResult:
        item = data.get("data") or data.get("inventory") or data
        in_stock = item.get("in_stock", True)
        stock_count = item.get("stock_count") or item.get("quantity") or item.get("available")

        return InventoryCheckResult(
            product_id="",
            merchant_product_id=str(item.get("id") or item.get("product_id") or ""),
            merchant_id=self.merchant_id,
            in_stock=in_stock,
            stock_count=stock_count,
            status=InventoryStatus.IN_STOCK if in_stock else InventoryStatus.OUT_OF_STOCK,
        )

    async def place_order(
        self,
        cart_items: list[dict[str, Any]],
        shipping_address: dict[str, Any],
        payment_reference: str,
    ) -> dict[str, Any]:
        base = self.config.get("base_url", "").rstrip("/")
        endpoint = self.config.get("endpoints", {}).get("orders", "/orders")
        url = f"{base}{endpoint}"

        payload = {
            "items": cart_items,
            "shipping_address": shipping_address,
            "payment_reference": payment_reference,
            "metadata": {"source": "agentpay"},
        }

        response = await self.client.post(url, json=payload)
        response.raise_for_status()
        return response.json()

    async def release_cart(
        self,
        cart_items: list[dict[str, Any]],
        payment_reference: str,
    ) -> dict[str, Any]:
        """Release reserved cart items (cancel pending order/hold)."""
        base = self.config.get("base_url", "").rstrip("/")
        endpoint = self.config.get("endpoints", {}).get("cancel_order", "/orders/{reference}/cancel")
        url = f"{base}{endpoint.format(reference=payment_reference)}"

        try:
            response = await self.client.post(url, json={"reason": "payment_failed", "source": "agentpay"})
            response.raise_for_status()
            response_data = await response.json()
            # Normalize response to include status
            if isinstance(response_data, dict):
                if "status" not in response_data:
                    response_data["status"] = "released"
                return response_data
            return {"status": "released", "data": response_data}
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                # Order not found - might not have been created yet
                return {"status": "not_found", "message": "No order to cancel"}
            raise


class ShopifyAdapter(MerchantAdapter):
    """Shopify Admin API adapter."""

    def _get_headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "X-Shopify-Access-Token": self.config.get("access_token", ""),
        }

    def _build_search_url(self, query: str, filters: dict[str, Any]) -> str:
        shop = self.config.get("shop", "")
        base = f"https://{shop}.myshopify.com/admin/api/2024-01"
        # Shopify uses GraphQL for complex queries, but REST for simple search
        return f"{base}/products.json?title={query}&limit=50"

    def _build_product_url(self, product_id: str) -> str:
        shop = self.config.get("shop", "")
        base = f"https://{shop}.myshopify.com/admin/api/2024-01"
        return f"{base}/products/{product_id}.json"

    def _build_inventory_url(self, product_id: str) -> str:
        shop = self.config.get("shop", "")
        base = f"https://{shop}.myshopify.com/admin/api/2024-01"
        # Get inventory levels for all variants
        return f"{base}/products/{product_id}/variants.json"

    def _parse_search_response(self, data: dict[str, Any]) -> list[Product]:
        products = []
        for item in data.get("products", []):
            # Use first variant for pricing
            variant = item.get("variants", [{}])[0]
            product = Product(
                source=ProductSource.API,
                merchant_id=self.merchant_id,
                merchant_product_id=str(item.get("id")),
                name=item.get("title", ""),
                price=Decimal(str(variant.get("price", 0))),
                currency=item.get("currency", "INR"),
                in_stock=variant.get("inventory_quantity", 0) > 0,
                stock_count=variant.get("inventory_quantity"),
                url=f"https://{self.config.get('shop')}.myshopify.com/products/{item.get('handle')}",
                image_url=item.get("image", {}).get("src") if item.get("image") else None,
                attributes={
                    "handle": item.get("handle"),
                    "product_type": item.get("product_type"),
                    "vendor": item.get("vendor"),
                    "variants": item.get("variants", []),
                },
            )
            products.append(product)
        return products

    def _parse_product_response(self, data: dict[str, Any]) -> Product:
        item = data.get("product", data)
        variant = item.get("variants", [{}])[0]
        return Product(
            source=ProductSource.API,
            merchant_id=self.merchant_id,
            merchant_product_id=str(item.get("id")),
            name=item.get("title", ""),
            price=Decimal(str(variant.get("price", 0))),
            currency=item.get("currency", "INR"),
            in_stock=variant.get("inventory_quantity", 0) > 0,
            stock_count=variant.get("inventory_quantity"),
            url=f"https://{self.config.get('shop')}.myshopify.com/products/{item.get('handle')}",
            image_url=item.get("image", {}).get("src") if item.get("image") else None,
            attributes={
                "handle": item.get("handle"),
                "product_type": item.get("product_type"),
                "vendor": item.get("vendor"),
                "variants": item.get("variants", []),
            },
        )

    def _parse_inventory_response(self, data: dict[str, Any]) -> InventoryCheckResult:
        variants = data.get("variants", [])
        total_stock = sum(v.get("inventory_quantity", 0) for v in variants)
        in_stock = total_stock > 0
        return InventoryCheckResult(
            product_id="",
            merchant_product_id="",
            merchant_id=self.merchant_id,
            in_stock=in_stock,
            stock_count=total_stock,
            status=InventoryStatus.IN_STOCK if in_stock else InventoryStatus.OUT_OF_STOCK,
        )

    async def place_order(
        self,
        cart_items: list[dict[str, Any]],
        shipping_address: dict[str, Any],
        payment_reference: str,
    ) -> dict[str, Any]:
        # Shopify creates draft orders
        shop = self.config.get("shop", "")
        base = f"https://{shop}.myshopify.com/admin/api/2024-01"
        url = f"{base}/draft_orders.json"

        line_items = [
            {"variant_id": item["variant_id"], "quantity": item["quantity"]}
            for item in cart_items
        ]

        payload = {
            "draft_order": {
                "line_items": line_items,
                "shipping_address": shipping_address,
                "note": f"AgentPay order: {payment_reference}",
                "tags": "agentpay",
            }
        }

        response = await self.client.post(url, json=payload)
        response.raise_for_status()
        return response.json()

    async def release_cart(
        self,
        cart_items: list[dict[str, Any]],
        payment_reference: str,
    ) -> dict[str, Any]:
        """Release Shopify draft order when payment fails."""
        shop = self.config.get("shop", "")
        base = f"https://{shop}.myshopify.com/admin/api/2024-01"
        # Find draft order by note/tags and delete it
        url = f"{base}/draft_orders.json"

        # Search for draft order with our payment reference
        response = await self.client.get(f"{url}?status=open&limit=50")
        response.raise_for_status()
        data = response.json()

        for draft in data.get("draft_orders", []):
            if payment_reference in draft.get("note", ""):
                # Delete the draft order
                delete_url = f"{base}/draft_orders/{draft['id']}.json"
                await self.client.delete(delete_url)
                return {"status": "released", "draft_order_id": draft["id"]}

        return {"status": "not_found", "message": "No draft order to cancel"}


class MerchantAgent:
    """Orchestrates multiple merchant adapters."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._adapters: dict[str, MerchantAdapter] = {}
        self._initialized = False

    def register_adapter(self, adapter: MerchantAdapter) -> None:
        """Register a merchant adapter."""
        self._adapters[adapter.merchant_id] = adapter

    def get_adapter(self, merchant_id: str) -> MerchantAdapter | None:
        """Get adapter for a merchant."""
        return self._adapters.get(merchant_id)

    def list_merchants(self) -> list[str]:
        """List registered merchant IDs."""
        return list(self._adapters.keys())

    async def initialize_from_config(self, merchant_configs: dict[str, dict[str, Any]]) -> None:
        """Initialize adapters from configuration."""
        for merchant_id, config in merchant_configs.items():
            adapter_type = config.get("type", "rest")
            if adapter_type == "shopify":
                adapter = ShopifyAdapter(merchant_id, config)
            elif adapter_type == "demo":
                from app.agents.demo_merchant import create_demo_merchant
                adapter = create_demo_merchant(config)
            else:
                adapter = GenericRESTAdapter(merchant_id, config)
            self.register_adapter(adapter)
        self._initialized = True

    async def search_all(
        self,
        query: str,
        merchant_ids: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        max_results: int = 10,
    ) -> list[ProductSearchResult]:
        """Search across multiple merchants in parallel."""
        merchant_ids = merchant_ids or list(self._adapters.keys())
        results = []

        async def search_one(merchant_id: str) -> ProductSearchResult | None:
            adapter = self.get_adapter(merchant_id)
            if not adapter:
                return None
            try:
                return await adapter.search(query, filters, max_results)
            except Exception as e:
                logger.warning(f"Search failed for {merchant_id}: {e}")
                return None

        tasks = [search_one(mid) for mid in merchant_ids]
        done = await asyncio.gather(*tasks, return_exceptions=True)

        for result in done:
            if isinstance(result, ProductSearchResult):
                results.append(result)

        return results

    async def verify_inventory(
        self,
        product_ids: dict[str, list[str]],  # merchant_id -> [product_ids]
    ) -> dict[str, list[InventoryCheckResult]]:
        """Verify inventory across multiple merchants."""
        results = {}

        async def check_merchant(merchant_id: str, ids: list[str]) -> list[InventoryCheckResult]:
            adapter = self.get_adapter(merchant_id)
            if not adapter:
                return []

            inventory_results = []
            for pid in ids:
                try:
                    result = await adapter.check_inventory(pid)
                    inventory_results.append(result)
                except Exception as e:
                    logger.warning(f"Inventory check failed for {merchant_id}/{pid}: {e}")
                    inventory_results.append(
                        InventoryCheckResult(
                            product_id="",
                            merchant_product_id=pid,
                            merchant_id=merchant_id,
                            in_stock=False,
                            stock_count=0,
                            status=InventoryStatus.UNKNOWN,
                        )
                    )
            return inventory_results

        tasks = [
            check_merchant(mid, pids)
            for mid, pids in product_ids.items()
        ]
        done = await asyncio.gather(*tasks, return_exceptions=True)

        for merchant_id, merchant_results in zip(product_ids.keys(), done):
            if isinstance(merchant_results, list):
                results[merchant_id] = merchant_results

        return results

    async def close_all(self) -> None:
        """Close all adapter connections."""
        for adapter in self._adapters.values():
            await adapter.close()


# Global agent instance
_merchant_agent: MerchantAgent | None = None


def get_merchant_agent() -> MerchantAgent:
    """Get or create the global merchant agent instance."""
    global _merchant_agent
    if _merchant_agent is None:
        _merchant_agent = MerchantAgent()
    return _merchant_agent