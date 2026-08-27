"""Shared test configuration and fixtures."""

import asyncio
import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from app.config import Settings
from app.models.session import AgentSession, CartItem
from app.models.product import Product, ProductSource, ProductSearchResult
from app.models.payment import CustomerDetails, PaymentLink, PaymentStatus


@pytest.fixture(scope="session")
def event_loop():
    """Create event loop for async tests."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
def mock_settings():
    """Mock application settings."""
    return Settings(
        environment="development",
        debug=True,
        redis_url="redis://localhost:6379/0",
        razorpay_key_id="rzp_test_mock",
        razorpay_key_secret="mock_secret",
        razorpay_webhook_secret="mock_webhook_secret",
        scraper_headless=True,
        mock_mode=True,
        enable_playwright=False,
        enable_merchant_apis=False,
        enable_razorpay=False,
    )


@pytest.fixture
def sample_session():
    """Create a sample agent session."""
    session = AgentSession(
        user_id="test_user",
        intent="Buy iPhone 15 under 70000",
    )
    session.cart.candidates = [
        CartItem(
            product_id=str(uuid4()),
            merchant_id="amazon",
            merchant_product_id="B012345678",
            name="iPhone 15 128GB Blue",
            quantity=1,
            unit_price=6999900,  # 69,999 INR in paise
            total_price=6999900,
            in_stock=True,
        ),
        CartItem(
            product_id=str(uuid4()),
            merchant_id="flipkart",
            merchant_product_id="FK123456",
            name="iPhone 15 128GB Pink",
            quantity=1,
            unit_price=6899900,
            total_price=6899900,
            in_stock=True,
        ),
    ]
    session.cart.selected = [session.cart.candidates[0]]
    session.cart.recalculate()
    return session


@pytest.fixture
def sample_product():
    """Create a sample product."""
    return Product(
        source=ProductSource.SCRAPER,
        merchant_id="amazon",
        merchant_product_id="B012345678",
        name="iPhone 15 128GB Blue",
        price=69999.00,
        currency="INR",
        in_stock=True,
        stock_count=50,
        url="https://www.amazon.in/dp/B012345678",
        image_url="https://example.com/iphone15.jpg",
        attributes={"color": "Blue", "storage": "128GB"},
    )


@pytest.fixture
def sample_products():
    """Create a list of sample products."""
    return [
        Product(
            source=ProductSource.SCRAPER,
            merchant_id="amazon",
            merchant_product_id="B012345678",
            name="iPhone 15 128GB Blue",
            price=69999.00,
            currency="INR",
            in_stock=True,
            url="https://www.amazon.in/dp/B012345678",
        ),
        Product(
            source=ProductSource.SCRAPER,
            merchant_id="flipkart",
            merchant_product_id="FK123456",
            name="iPhone 15 128GB Pink",
            price=68999.00,
            currency="INR",
            in_stock=True,
            url="https://www.flipkart.com/p/FK123456",
        ),
        Product(
            source=ProductSource.API,
            merchant_id="shopify",
            merchant_product_id="SP789012",
            name="iPhone 15 128GB Green",
            price=67999.00,
            currency="INR",
            in_stock=False,
            url="https://shop.example.com/products/SP789012",
        ),
    ]


@pytest.fixture
def sample_search_result(sample_products):
    """Create a sample search result."""
    return ProductSearchResult(
        query="iPhone 15",
        products=sample_products,
        total_found=3,
        search_time_ms=1250.0,
        source=ProductSource.SCRAPER,
        merchant_id="amazon",
    )


@pytest.fixture
def sample_customer():
    """Create a sample customer."""
    return CustomerDetails(
        name="Test User",
        email="test@example.com",
        phone="9999999999",
        address="123 Test Street",
        city="Mumbai",
        state="Maharashtra",
        postal_code="400001",
    )


@pytest.fixture
def sample_payment_link():
    """Create a sample payment link."""
    return PaymentLink(
        id="plink_test123",
        entity="payment_link",
        amount=6999900,
        amount_paid=0,
        currency="INR",
        status=PaymentStatus.CREATED,
        customer=CustomerDetails(
            name="Test User",
            email="test@example.com",
            phone="9999999999",
        ),
        notify={"sms": True, "email": True, "whatsapp": False},
        upi_link=True,
        short_url="https://rzp.io/i/test123",
        created_at=1234567890,
    )


@pytest.fixture
def mock_redis():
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
    mock.ping = AsyncMock(return_value=True)
    return mock


@pytest.fixture
def mock_playwright_page():
    """Create a mock Playwright page."""
    page = AsyncMock()
    page.goto = AsyncMock()
    page.wait_for_selector = AsyncMock()
    page.query_selector_all = AsyncMock(return_value=[])
    page.query_selector = AsyncMock(return_value=None)
    page.close = AsyncMock()
    return page


@pytest.fixture
def mock_playwright_context(mock_playwright_page):
    """Create a mock Playwright browser context."""
    context = AsyncMock()
    context.new_page = AsyncMock(return_value=mock_playwright_page)
    context.close = AsyncMock()
    return context


@pytest.fixture
def mock_playwright_browser(mock_playwright_context):
    """Create a mock Playwright browser."""
    browser = AsyncMock()
    browser.new_context = AsyncMock(return_value=mock_playwright_context)
    browser.close = AsyncMock()
    return browser


@pytest.fixture
def mock_playwright(mock_playwright_browser):
    """Create a mock Playwright instance."""
    playwright = AsyncMock()
    playwright.chromium.launch = AsyncMock(return_value=mock_playwright_browser)
    playwright.stop = AsyncMock()
    return playwright


@pytest_asyncio.fixture(autouse=True)
async def reset_merchant_agent_singleton():
    """Reset the merchant_agent singleton between tests to prevent state leakage."""
    import app.agents.merchant_agent as merchant_agent_module
    merchant_agent_module._merchant_agent = None
    yield
    merchant_agent_module._merchant_agent = None