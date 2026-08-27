"""Product and inventory models."""

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_serializer


class ProductSource(str, Enum):
    """Source of product data."""

    SCRAPER = "scraper"
    API = "api"
    CACHE = "cache"


class InventoryStatus(str, Enum):
    """Inventory availability status."""

    IN_STOCK = "in_stock"
    LOW_STOCK = "low_stock"
    OUT_OF_STOCK = "out_of_stock"
    UNKNOWN = "unknown"


class Product(BaseModel):
    """Unified product schema across all sources."""

    id: UUID = Field(default_factory=uuid4)
    source: ProductSource
    merchant_id: str
    merchant_product_id: str
    name: str
    price: Decimal  # Will be converted to paise for calculations
    currency: str = "INR"
    in_stock: bool = True
    stock_count: int | None = None
    inventory_status: InventoryStatus = InventoryStatus.UNKNOWN
    url: str
    image_url: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)  # size, color, brand, etc.
    scraped_at: datetime = Field(default_factory=datetime.utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_serializer("id")
    def serialize_uuid(self, value: UUID) -> str:
        return str(value)

    @field_serializer("price")
    def serialize_price(self, value: Decimal) -> int:
        """Serialize price as paise (integer)."""
        return int(value * 100)

    @property
    def price_paise(self) -> int:
        """Get price in paise."""
        return int(self.price * 100)

    def to_cart_item(self, quantity: int = 1) -> "CartItem":
        """Convert to cart item."""
        from app.models.session import CartItem

        return CartItem(
            product_id=str(self.id),
            merchant_id=self.merchant_id,
            merchant_product_id=self.merchant_product_id,
            name=self.name,
            quantity=quantity,
            unit_price=self.price_paise,
            total_price=self.price_paise * quantity,
            attributes=self.attributes.copy(),
            in_stock=self.in_stock,
        )


class ProductSearchResult(BaseModel):
    """Result of a product search."""

    query: str
    products: list[Product]
    total_found: int
    search_time_ms: float
    source: ProductSource
    merchant_id: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class InventoryCheckResult(BaseModel):
    """Result of inventory verification."""

    product_id: str
    merchant_product_id: str
    merchant_id: str
    in_stock: bool
    stock_count: int | None
    status: InventoryStatus
    checked_at: datetime = Field(default_factory=datetime.utcnow)
    reserved: bool = False  # Whether inventory was reserved
    reservation_expires: datetime | None = None