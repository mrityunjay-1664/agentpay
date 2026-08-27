"""Scraper agent for browser-based product discovery."""

from __future__ import annotations

import asyncio
import random
import time
from decimal import Decimal
from typing import Any
from urllib.parse import quote_plus, urljoin

from tenacity import retry, stop_after_attempt, wait_exponential_jitter

from app.config import get_settings
from app.models.product import Product, ProductSearchResult, ProductSource
from app.services.cache_service import get_cache_service
from app.services.selector_registry import get_selector_registry
from app.services.logging import get_logger

logger = get_logger(__name__)

# Lazy import for Playwright - only loaded when needed
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext, Page
    from app.config import Settings

_playwright_module = None
_Browser = None
_BrowserContext = None
_Page = None
_async_playwright = None


def _get_playwright():
    """Lazy load Playwright module."""
    global _playwright_module, _Browser, _BrowserContext, _Page, _async_playwright
    if _playwright_module is None:
        try:
            from playwright.async_api import (
                Browser,
                BrowserContext,
                Page,
                async_playwright,
            )
            _playwright_module = True
            _Browser = Browser
            _BrowserContext = BrowserContext
            _Page = Page
            _async_playwright = async_playwright
        except ImportError:
            _playwright_module = False
    return _playwright_module


async def _apply_stealth(page: Page) -> None:
    """Apply stealth techniques to avoid bot detection."""
    # Override navigator properties
    await page.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
        window.chrome = { runtime: {} };
        Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
        Object.defineProperty(navigator, 'languages', { get: () => ['en-IN', 'en'] });
        Object.defineProperty(navigator, 'platform', { get: () => 'Win32' });
    """)

    # Mock permissions
    await page.add_init_script("""
        const originalQuery = window.navigator.permissions.query;
        window.navigator.permissions.query = (parameters) => (
            parameters.name === 'notifications' ?
                Promise.resolve({ state: Notification.permission }) :
                originalQuery(parameters)
        );
    """)


async def _get_stealth_browser_context(browser, settings) -> BrowserContext:
    """Create a browser context with stealth configuration."""
    context = await browser.new_context(
        user_agent=settings.scraper_user_agent,
        viewport={"width": 1920, "height": 1080},
        locale="en-IN",
        timezone_id="Asia/Kolkata",
        # Reduce fingerprinting surface
        device_scale_factor=1,
        is_mobile=False,
        has_touch=False,
        color_scheme="light",
    )

    # Apply stealth to all pages in this context
    await _apply_stealth(context)

    return context


class ScraperAgent:
    """Browser automation agent for scraping product data."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._selector_registry = get_selector_registry()
        self._cache = get_cache_service()
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._playwright = None
        self._domain_last_request: dict[str, float] = {}
        self._domain_request_counts: dict[str, int] = {}
        # Track stealth mode
        self._stealth_mode = getattr(self._settings, 'scraper_stealth_mode', False)

    async def initialize(self) -> None:
        """Initialize Playwright browser."""
        if not self._settings.enable_playwright:
            return

        if not _get_playwright():
            raise RuntimeError("Playwright not installed. Run: pip install playwright && playwright install chromium")

        self._playwright = await _async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=self._settings.scraper_headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-web-security",  # For cross-origin iframes
                "--disable-features=IsolateOrigins,site-per-process",
            ],
        )

        # Create context with or without stealth
        if self._stealth_mode:
            self._context = await _get_stealth_browser_context(self._browser, self._settings)
        else:
            self._context = await self._browser.new_context(
                user_agent=self._settings.scraper_user_agent,
                viewport={"width": 1920, "height": 1080},
                locale="en-IN",
                timezone_id="Asia/Kolkata",
            )
            # Basic stealth even when not in full stealth mode
            await self._context.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                window.chrome = { runtime: {} };
                Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
            """)

    async def close(self) -> None:
        """Close browser and cleanup."""
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def _respect_rate_limit(self, domain: str) -> None:
        """Enforce rate limiting per domain."""
        selectors = self._selector_registry.get_or_default(domain)
        rpm = selectors.get_rate_limit("requests_per_minute", 30)
        min_interval = 60.0 / rpm

        now = time.time()
        last_request = self._domain_last_request.get(domain, 0)
        elapsed = now - last_request

        if elapsed < min_interval:
            await asyncio.sleep(min_interval - elapsed + random.uniform(0, 0.5))

        self._domain_last_request[domain] = time.time()

    async def _get_page(self) -> Page:
        """Get a new page from the browser context."""
        if not self._context:
            await self.initialize()
        if not self._context:
            raise RuntimeError("Browser context not initialized")
        return await self._context.new_page()

    def _extract_domain(self, url: str) -> str:
        """Extract domain from URL for rate limiting."""
        from urllib.parse import urlparse
        return urlparse(url).netloc

    @retry(
        wait=wait_exponential_jitter(initial=1, max=10),
        stop=stop_after_attempt(3),
    )
    async def search_products(
        self,
        query: str,
        merchant_id: str,
        max_results: int = 20,
    ) -> ProductSearchResult:
        """
        Search for products on a merchant site.
        Returns ProductSearchResult with found products.
        """
        start_time = time.time()

        # Check cache first
        cached = await self._cache.get_cached_search_results(query, merchant_id)
        if cached:
            cached.search_time_ms = (time.time() - start_time) * 1000
            cached.source = ProductSource.CACHE
            return cached

        selectors = self._selector_registry.get_or_default(merchant_id)
        base_url = selectors.base_url
        search_url = f"{base_url}/s?k={quote_plus(query)}" if merchant_id == "amazon" else f"{base_url}/search?q={quote_plus(query)}"

        domain = self._extract_domain(base_url)
        await self._respect_rate_limit(domain)

        page = await self._get_page()
        products = []

        try:
            await page.goto(search_url, wait_until="networkidle", timeout=self._settings.scraper_timeout * 1000)

            # Wait for results to load
            await page.wait_for_selector(selectors.get("search_results"), timeout=10000)

            # Extract product elements
            product_elements = await page.query_selector_all(selectors.get("search_results"))
            product_elements = product_elements[:max_results]

            for idx, element in enumerate(product_elements):
                try:
                    product = await self._extract_product_from_element(
                        element, selectors, base_url, merchant_id
                    )
                    if product:
                        products.append(product)
                except Exception as e:
                    logger.warning(f"Failed to extract product {idx}: {e}")
                    continue

            # Cache results
            if products:
                await self._cache.cache_search_results(query, merchant_id, products)

        finally:
            await page.close()

        search_time_ms = (time.time() - start_time) * 1000
        return ProductSearchResult(
            query=query,
            products=products,
            total_found=len(products),
            search_time_ms=search_time_ms,
            source=ProductSource.SCRAPER,
            merchant_id=merchant_id,
        )

    async def _extract_product_from_element(
        self,
        element: Page,
        selectors: Any,
        base_url: str,
        merchant_id: str,
    ) -> Product | None:
        """Extract product data from a search result element."""
        try:
            # Title
            title_el = await element.query_selector(selectors.get("product_title"))
            title = await title_el.inner_text() if title_el else ""
            title = title.strip()

            # Price
            price_el = await element.query_selector(selectors.get("product_price"))
            price_text = await price_el.inner_text() if price_el else ""
            price = self._parse_price(price_text)

            # URL
            url_el = await element.query_selector(selectors.get("product_url"))
            href = await url_el.get_attribute("href") if url_el else ""
            product_url = urljoin(base_url, href) if href else ""

            # Image
            img_el = await element.query_selector("img")
            img_src = await img_el.get_attribute("src") if img_el else None

            # Rating
            rating_el = await element.query_selector(selectors.get("product_rating"))
            rating_text = await rating_el.inner_text() if rating_el else ""

            if not title or price is None:
                return None

            # Extract merchant product ID from URL
            merchant_product_id = self._extract_product_id(product_url, merchant_id)

            return Product(
                source=ProductSource.SCRAPER,
                merchant_id=merchant_id,
                merchant_product_id=merchant_product_id,
                name=title,
                price=Decimal(str(price)),
                currency="INR",
                in_stock=True,  # Assume in stock from search results
                url=product_url,
                image_url=img_src,
                attributes={
                    "rating_text": rating_text,
                    "search_rank": idx + 1,
                },
            )
        except Exception as e:
            logger.warning(f"Error extracting product: {e}")
            return None

    def _parse_price(self, price_text: str) -> float | None:
        """Parse price from text (Indian format)."""
        import re
        # Remove currency symbols, commas, spaces
        cleaned = re.sub(r"[₹,\s]", "", price_text)
        # Handle decimal
        try:
            return float(cleaned)
        except ValueError:
            return None

    def _extract_product_id(self, url: str, merchant_id: str) -> str:
        """Extract merchant product ID from URL."""
        import re
        if merchant_id == "amazon":
            match = re.search(r"/dp/([A-Z0-9]{10})", url)
            if match:
                return match.group(1)
            match = re.search(r"/gp/product/([A-Z0-9]{10})", url)
            if match:
                return match.group(1)
        elif merchant_id == "flipkart":
            match = re.search(r"/p/([a-zA-Z0-9]+)", url)
            if match:
                return match.group(1)
        # Fallback: use last path segment
        return url.split("/")[-1].split("?")[0]

    async def get_product_details(
        self,
        product_url: str,
        merchant_id: str,
    ) -> Product | None:
        """Get detailed product information from product page."""
        domain = self._extract_domain(product_url)
        await self._respect_rate_limit(domain)

        selectors = self._selector_registry.get_or_default(merchant_id)
        page = await self._get_page()

        try:
            await page.goto(product_url, wait_until="networkidle", timeout=self._settings.scraper_timeout * 1000)

            # Wait for price element
            price_selector = selectors.get_detail("price")
            await page.wait_for_selector(price_selector, timeout=10000)

            # Extract details
            title_el = await page.query_selector(selectors.get_detail("title"))
            title = await title_el.inner_text() if title_el else ""

            price_el = await page.query_selector(price_selector)
            price_text = await price_el.inner_text() if price_el else ""
            price = self._parse_price(price_text)

            stock_el = await page.query_selector(selectors.get_detail("stock"))
            stock_text = await stock_el.inner_text() if stock_el else ""
            in_stock = self._parse_stock_status(stock_text)

            # Images
            img_elements = await page.query_selector_all(selectors.get_detail("images"))
            images = []
            for img in img_elements[:5]:
                src = await img.get_attribute("src")
                if src:
                    images.append(src)

            if not title or price is None:
                return None

            merchant_product_id = self._extract_product_id(product_url, merchant_id)

            return Product(
                source=ProductSource.SCRAPER,
                merchant_id=merchant_id,
                merchant_product_id=merchant_product_id,
                name=title.strip(),
                price=Decimal(str(price)),
                currency="INR",
                in_stock=in_stock,
                url=product_url,
                image_url=images[0] if images else None,
                attributes={
                    "images": images,
                    "stock_text": stock_text,
                },
            )
        except Exception as e:
            logger.warning(f"Error getting product details: {e}")
            return None
        finally:
            await page.close()

    def _parse_stock_status(self, stock_text: str) -> bool:
        """Parse stock status from text."""
        stock_text = stock_text.lower()
        out_of_stock_indicators = [
            "out of stock",
            "unavailable",
            "sold out",
            "currently unavailable",
            "out of stock.",
        ]
        return not any(indicator in stock_text for indicator in out_of_stock_indicators)

    async def check_inventory(
        self,
        product_url: str,
        merchant_id: str,
        quantity: int = 1,
    ) -> tuple[bool, int | None]:
        """
        Check real-time inventory for a product.
        Returns (in_stock, stock_count).
        """
        # Check cache first
        merchant_product_id = self._extract_product_id(product_url, merchant_id)
        cached = await self._cache.get_cached_inventory(merchant_id, merchant_product_id)
        if cached:
            return cached.in_stock, cached.stock_count

        # Scrape detail page
        product = await self.get_product_details(product_url, merchant_id)
        if product:
            await self._cache.cache_inventory(
                merchant_id,
                merchant_product_id,
                product.in_stock,
            )
            return product.in_stock, product.stock_count

        return False, None


# Global agent instance
_scraper_agent: ScraperAgent | None = None


async def get_scraper_agent() -> ScraperAgent:
    """Get or create the global scraper agent instance."""
    global _scraper_agent
    if _scraper_agent is None:
        _scraper_agent = ScraperAgent()
        await _scraper_agent.initialize()
    return _scraper_agent