"""
Demo merchant adapter for testing and development.
Simulates a real merchant API with realistic behavior.
"""

import asyncio
import random
import time
from decimal import Decimal
from typing import Any
from uuid import uuid4

from app.agents.merchant_agent import MerchantAdapter
from app.models.product import (
    InventoryCheckResult,
    InventoryStatus,
    Product,
    ProductSearchResult,
    ProductSource,
)


class DemoMerchantAdapter(MerchantAdapter):
    """
    Demo merchant adapter that simulates a real e-commerce API.
    Useful for testing without real merchant integrations.
    """

    def __init__(self, config: dict[str, Any] | None = None, cache_service: Any | None = None) -> None:
        config = config or {}
        super().__init__("demo", config, cache_service=None)
        self._delay_ms = config.get("delay_ms", 100)  # Simulate network latency
        self._failure_rate = config.get("failure_rate", 0.0)  # 0.0 to 1.0

        # Initialize inventory first (before generating products)
        self._inventory = {}

        # Generate products (which may reference inventory)
        self._products = self._generate_demo_products()

        # Populate inventory with default stock after products are generated
        self._inventory = {p.merchant_product_id: 50 for p in self._products}

    def _generate_demo_products(self) -> list[Product]:
        """Generate a catalog of demo products."""
        categories = [
            ("Electronics", ["iPhone 15 Pro", "Samsung Galaxy S24", "MacBook Air M3", "iPad Pro", "Sony WH-1000XM5"]),
            ("Clothing", ["Nike Air Max", "Adidas Ultraboost", "Levi's 501", "Uniqlo T-Shirt", "Patagonia Fleece"]),
            ("Home", ["Instant Pot", "Dyson V15", "Nespresso Machine", "Weighted Blanket", "Air Purifier"]),
            ("Books", ["Atomic Habits", "Sapiens", "The Psychology of Money", "Project Hail Mary", "Educated"]),
        ]

        products = []
        for cat_idx, (category, names) in enumerate(categories):
            for name_idx, name in enumerate(names):
                base_price = random.randint(500, 150000)  # ₹500 to ₹1.5L
                mp_id = f"DEMO-{cat_idx}-{name_idx}"
                product = Product(
                    source=ProductSource.API,
                    merchant_id=self.merchant_id,
                    merchant_product_id=mp_id,
                    name=name,
                    price=Decimal(str(random.randint(500, 150000))),
                    currency="INR",
                    in_stock=True,
                    stock_count=50,  # Default stock
                    url=f"https://demo-merchant.com/products/{mp_id}",
                    image_url=f"https://demo-merchant.com/images/{mp_id}.jpg",
                    attributes={
                        "category": category,
                        "brand": f"DemoBrand-{cat_idx}",
                        "sku": f"SKU-{mp_id}",
                    },
                )
                products.append(product)

        return products

    def _get_headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.get('api_key', 'demo-key')}",
        }

    def _build_search_url(self, query: str, filters: dict[str, Any]) -> str:
        return f"{self.config.get('base_url', 'https://api.demo-merchant.com')}/search"

    def _build_product_url(self, product_id: str) -> str:
        return f"{self.config.get('base_url', 'https://api.demo-merchant.com')}/products/{product_id}"

    def _build_inventory_url(self, product_id: str) -> str:
        return f"{self.config.get('base_url', 'https://api.demo-merchant.com')}/products/{product_id}/inventory"

    async def _simulate_network(self) -> None:
        """Simulate network delay and potential failures."""
        await asyncio.sleep(self._delay_ms / 1000)
        if random.random() < self._failure_rate:
            raise RuntimeError("Simulated network failure")

    def _parse_search_response(self, data: dict[str, Any]) -> list[Product]:
        """Parse search response - returns filtered demo products."""
        query = data.get("q", "").lower()
        filtered = []

        for product in self._products:
            if not query or query in product.name.lower() or query in product.attributes.get("category", "").lower():
                # Add some randomness to stock
                if random.random() > 0.1:  # 90% in stock
                    filtered.append(product)

        return filtered[:20]  # Limit results

    def _parse_product_response(self, data: dict[str, Any]) -> Product:
        """Parse product detail response."""
        product_id = data.get("id", "")
        for product in self._products:
            if product.merchant_product_id == product_id:
                return product
        # Return first product if not found
        return self._products[0]

    def _parse_inventory_response(self, data: dict[str, Any]) -> InventoryCheckResult:
        """Parse inventory check response."""
        product_id = data.get("id", "")
        stock = self._inventory.get(product_id, 0)
        in_stock = stock > 0

        return InventoryCheckResult(
            product_id="",
            merchant_product_id=product_id,
            merchant_id=self.merchant_id,
            in_stock=in_stock,
            stock_count=stock,
            status=InventoryStatus.IN_STOCK if in_stock else InventoryStatus.OUT_OF_STOCK,
        )

    async def search(
        self,
        query: str,
        filters: dict[str, Any] | None = None,
        max_results: int = 20,
    ) -> ProductSearchResult:
        """Search demo products."""
        await self._simulate_network()

        filtered = self._parse_search_response({"q": query, **(filters or {})})
        products = filtered[:max_results]

        return ProductSearchResult(
            query=query,
            products=products,
            total_found=len(products),
            search_time_ms=random.uniform(50, 300),
            source=ProductSource.API,
            merchant_id=self.merchant_id,
        )

    async def get_product(self, product_id: str) -> Product | None:
        """Get demo product details."""
        await self._simulate_network()

        for product in self._products:
            if product.merchant_product_id == product_id:
                return product
        return None

    async def check_inventory(
        self,
        product_id: str,
        quantity: int = 1,
    ) -> InventoryCheckResult:
        """Check demo inventory."""
        await self._simulate_network()

        stock = self._inventory.get(product_id, 0)
        in_stock = stock >= quantity

        return InventoryCheckResult(
            product_id="",
            merchant_product_id=product_id,
            merchant_id=self.merchant_id,
            in_stock=in_stock,
            stock_count=stock,
            status=InventoryStatus.IN_STOCK if in_stock else InventoryStatus.OUT_OF_STOCK,
        )

    async def place_order(
        self,
        cart_items: list[dict[str, Any]],
        shipping_address: dict[str, Any],
        payment_reference: str,
    ) -> dict[str, Any]:
        """Place a demo order."""
        await self._simulate_network()

        if random.random() < self._failure_rate:
            raise RuntimeError("Simulated order placement failure")

        order_id = f"DEMO-ORD-{uuid4().hex[:12].upper()}"

        # Decrease inventory
        for item in cart_items:
            pid = item.get("merchant_product_id")
            qty = item.get("quantity", 1)
            if pid in self._inventory:
                self._inventory[pid] = max(0, self._inventory[pid] - qty)

        return {
            "id": order_id,
            "status": "confirmed",
            "payment_reference": payment_reference,
            "items": [
                {
                    "merchant_product_id": item.get("merchant_product_id"),
                    "quantity": item.get("quantity"),
                    "unit_price": item.get("unit_price"),
                }
                for item in cart_items
            ],
            "shipping_address": shipping_address,
            "created_at": int(time.time()),
        }

    async def release_cart(
        self,
        cart_items: list[dict[str, Any]],
        payment_reference: str,
    ) -> dict[str, Any]:
        """Release a demo cart (no-op for demo)."""
        await self._simulate_network()
        return {"status": "released", "payment_reference": payment_reference}

    async def close(self) -> None:
        """Close the adapter."""
        pass


def create_demo_merchant(config: dict[str, Any] | None = None, cache_service: Any | None = None) -> DemoMerchantAdapter:
    """Factory function to create a demo merchant adapter."""
    default_config = {
        "base_url": "https://api.demo-merchant.com",
        "api_key": "demo-key-12345",
        "delay_ms": 100,
        "failure_rate": 0.0,
    }
    if config:
        default_config.update(config)
    return DemoMerchantAdapter(default_config, cache_service=cache_service)