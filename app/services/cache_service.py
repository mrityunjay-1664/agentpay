"""Product and inventory cache service."""

from typing import Any

from app.models.product import Product, ProductSearchResult, ProductSource
from app.services.redis_service import get_redis_service


class CacheService:
    """Service for caching product search results and inventory data."""

    def __init__(self) -> None:
        self._redis = get_redis_service()

    # Product Search Cache
    async def cache_search_results(
        self,
        query: str,
        merchant_id: str,
        results: list[Product],
        ttl: int | None = None,
    ) -> bool:
        """Cache product search results."""
        key = f"search:{merchant_id}:{query.lower().strip()}"
        search_result = ProductSearchResult(
            query=query,
            products=results,
            total_found=len(results),
            search_time_ms=0.0,
            source=ProductSource.CACHE,
            merchant_id=merchant_id,
        )
        return await self._redis.set_cache(key, search_result, ttl)

    async def get_cached_search_results(
        self,
        query: str,
        merchant_id: str,
    ) -> ProductSearchResult | None:
        """Get cached product search results."""
        key = f"search:{merchant_id}:{query.lower().strip()}"
        return await self._redis.get_cache(key, ProductSearchResult)

    async def invalidate_search_cache(self, query: str, merchant_id: str) -> bool:
        """Invalidate search cache for a query."""
        key = f"search:{merchant_id}:{query.lower().strip()}"
        return await self._redis.delete_cache(key)

    # Individual Product Cache
    async def cache_product(self, product: Product, ttl: int | None = None) -> bool:
        """Cache a single product."""
        key = f"product:{product.merchant_id}:{product.merchant_product_id}"
        return await self._redis.set_cache(key, product, ttl)

    async def get_cached_product(
        self,
        merchant_id: str,
        merchant_product_id: str,
    ) -> Product | None:
        """Get a cached product."""
        key = f"product:{merchant_id}:{merchant_product_id}"
        return await self._redis.get_cache(key, Product)

    async def invalidate_product_cache(
        self,
        merchant_id: str,
        merchant_product_id: str,
    ) -> bool:
        """Invalidate product cache."""
        key = f"product:{merchant_id}:{merchant_product_id}"
        return await self._redis.delete_cache(key)

    # Inventory Cache
    async def cache_inventory(
        self,
        merchant_id: str,
        merchant_product_id: str,
        in_stock: bool,
        stock_count: int | None = None,
        ttl: int = 60,  # Short TTL for inventory
    ) -> bool:
        """Cache inventory status."""
        from app.models.product import InventoryCheckResult, InventoryStatus

        key = f"inventory:{merchant_id}:{merchant_product_id}"
        status = InventoryStatus.IN_STOCK if in_stock else InventoryStatus.OUT_OF_STOCK
        if stock_count is not None and stock_count > 0 and stock_count < 10:
            status = InventoryStatus.LOW_STOCK

        result = InventoryCheckResult(
            product_id="",
            merchant_product_id=merchant_product_id,
            merchant_id=merchant_id,
            in_stock=in_stock,
            stock_count=stock_count,
            status=status,
        )
        return await self._redis.set_cache(key, result, ttl)

    async def get_cached_inventory(
        self,
        merchant_id: str,
        merchant_product_id: str,
    ) -> "InventoryCheckResult | None":
        """Get cached inventory status."""
        from app.models.product import InventoryCheckResult

        key = f"inventory:{merchant_id}:{merchant_product_id}"
        return await self._redis.get_cache(key, InventoryCheckResult)

    # Bulk Operations
    async def cache_products_bulk(
        self,
        products: list[Product],
        ttl: int | None = None,
    ) -> int:
        """Cache multiple products at once."""
        count = 0
        for product in products:
            if await self.cache_product(product, ttl):
                count += 1
        return count

    async def get_products_bulk(
        self,
        merchant_id: str,
        merchant_product_ids: list[str],
    ) -> dict[str, Product]:
        """Get multiple products from cache."""
        results = {}
        for mp_id in merchant_product_ids:
            product = await self.get_cached_product(merchant_id, mp_id)
            if product:
                results[mp_id] = product
        return results


# Global service instance
_cache_service: CacheService | None = None


def get_cache_service() -> CacheService:
    """Get or create the global cache service instance."""
    global _cache_service
    if _cache_service is None:
        _cache_service = CacheService()
    return _cache_service