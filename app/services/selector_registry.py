"""Selector registry for merchant site scraping."""

import yaml
from pathlib import Path
from typing import Any
from dataclasses import dataclass, field

from app.config import get_settings
from app.services.logging import get_logger

logger = get_logger(__name__)


@dataclass
class MerchantSelectors:
    """Selectors for a specific merchant."""

    merchant: str
    base_url: str
    selectors: dict[str, str] = field(default_factory=dict)
    rate_limit: dict[str, int] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    pagination: dict[str, Any] = field(default_factory=dict)
    detail_selectors: dict[str, str] = field(default_factory=dict)

    def get(self, key: str, default: str = "") -> str:
        """Get selector with fallback."""
        return self.selectors.get(key, default)

    def get_detail(self, key: str, default: str = "") -> str:
        """Get detail page selector with fallback."""
        return self.detail_selectors.get(key, default)

    def get_rate_limit(self, key: str, default: int = 30) -> int:
        """Get rate limit value."""
        return self.rate_limit.get(key, default)


class SelectorRegistry:
    """Registry of merchant selectors loaded from YAML files."""

    def __init__(self, registry_path: str | Path | None = None) -> None:
        self._settings = get_settings()
        self._registry_path = Path(registry_path) if registry_path else self._settings.selector_registry_dir
        self._merchants: dict[str, MerchantSelectors] = {}
        self._loaded = False

    def load(self) -> None:
        """Load all selector YAML files from registry directory."""
        if self._loaded:
            return

        if not self._registry_path.exists():
            self._registry_path.mkdir(parents=True, exist_ok=True)
            self._create_default_selectors()
            return

        for yaml_file in self._registry_path.glob("*.yaml"):
            try:
                with open(yaml_file, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f)
                if data and "merchant" in data:
                    merchant = MerchantSelectors(**data)
                    self._merchants[merchant.merchant] = merchant
            except Exception as e:
                logger.warning(f"Failed to load selector file {yaml_file}: {e}")

        self._loaded = True

    def _create_default_selectors(self) -> None:
        """Create default selector files for common merchants."""
        defaults = {
            "amazon": {
                "merchant": "amazon",
                "base_url": "https://www.amazon.in",
                "selectors": {
                    "search_results": "[data-component-type='s-search-result']",
                    "product_title": "h2 a span",
                    "product_price": ".a-price-whole",
                    "product_rating": "[aria-label*='stars']",
                    "product_url": "h2 a",
                    "next_page": ".s-pagination-next",
                },
                "detail_selectors": {
                    "price": "#corePriceDisplay_desktop_feature_div .a-price-whole",
                    "stock": "#availability span",
                    "title": "#productTitle",
                    "images": "#imgTagWrapperId img",
                    "add_to_cart": "#add-to-cart-button",
                },
                "rate_limit": {"requests_per_minute": 30},
                "pagination": {"type": "query_param", "param": "page", "max_pages": 10},
            },
            "flipkart": {
                "merchant": "flipkart",
                "base_url": "https://www.flipkart.com",
                "selectors": {
                    "search_results": "[data-id]",
                    "product_title": "._4rR01T, .s1Q9rs",
                    "product_price": "._30jeq3",
                    "product_rating": "._3LWZlK",
                    "product_url": "._1fQZEK, ._2rpwqI",
                    "next_page": "._1LKTO3",
                },
                "detail_selectors": {
                    "price": "._30jeq3._16Jk6d",
                    "stock": "._16FRp0",
                    "title": "._35KyD6",
                    "images": "._396cs4 img",
                    "add_to_cart": "._2KpZ6l._2U9uOA._3v1-ww",
                },
                "rate_limit": {"requests_per_minute": 20},
                "pagination": {"type": "query_param", "param": "page", "max_pages": 10},
            },
            "generic": {
                "merchant": "generic",
                "base_url": "",
                "selectors": {
                    "search_results": ".product, .item, [data-product]",
                    "product_title": "h3, h2, .title, .name",
                    "product_price": ".price, .cost, [data-price]",
                    "product_url": "a",
                },
                "detail_selectors": {
                    "price": ".price, [data-price]",
                    "stock": ".stock, .availability",
                    "title": "h1, .product-title",
                    "add_to_cart": "button[type='submit'], .add-to-cart",
                },
                "rate_limit": {"requests_per_minute": 60},
                "pagination": {"type": "query_param", "param": "page", "max_pages": 5},
            },
        }

        for merchant_id, data in defaults.items():
            file_path = self._registry_path / f"{merchant_id}.yaml"
            with open(file_path, "w", encoding="utf-8") as f:
                yaml.dump(data, f, default_flow_style=False, sort_keys=False)
            self._merchants[merchant_id] = MerchantSelectors(**data)

        self._loaded = True

    def get(self, merchant_id: str) -> MerchantSelectors | None:
        """Get selectors for a merchant."""
        if not self._loaded:
            self.load()
        return self._merchants.get(merchant_id)

    def get_or_default(self, merchant_id: str) -> MerchantSelectors:
        """Get selectors for a merchant, falling back to generic."""
        merchant = self.get(merchant_id)
        if merchant is None:
            merchant = self.get("generic")
        if merchant is None:
            raise ValueError(f"No selectors found for merchant: {merchant_id}")
        return merchant

    def list_merchants(self) -> list[str]:
        """List all registered merchant IDs."""
        if not self._loaded:
            self.load()
        return list(self._merchants.keys())

    def register(self, merchant: MerchantSelectors) -> None:
        """Register a new merchant selector set."""
        self._merchants[merchant.merchant] = merchant

    def reload(self) -> None:
        """Reload all selectors from disk."""
        self._merchants.clear()
        self._loaded = False
        self.load()


# Global registry instance
_selector_registry: SelectorRegistry | None = None


def get_selector_registry() -> SelectorRegistry:
    """Get or create the global selector registry instance."""
    global _selector_registry
    if _selector_registry is None:
        _selector_registry = SelectorRegistry()
    return _selector_registry