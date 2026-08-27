"""Unit tests for models."""

import pytest
from decimal import Decimal
from uuid import uuid4

from app.models.session import AgentSession, Cart, CartItem, SessionState, NegotiationStep
from app.models.product import Product, ProductSource, InventoryStatus, ProductSearchResult
from app.models.payment import CustomerDetails, PaymentLink, PaymentStatus, PaymentMethod


class TestSessionModels:
    """Tests for session models."""

    def test_session_creation(self):
        """Test creating a new session."""
        session = AgentSession(user_id="user123", intent="Buy iPhone")
        assert session.user_id == "user123"
        assert session.intent == "Buy iPhone"
        assert session.state == SessionState.INIT
        assert session.session_id is not None

    def test_session_state_transition(self):
        """Test valid state transitions."""
        session = AgentSession(user_id="user123")
        session.transition_to(SessionState.SEARCHING)
        assert session.state == SessionState.SEARCHING

        session.transition_to(SessionState.VERIFYING)
        assert session.state == SessionState.VERIFYING

    def test_invalid_state_transition(self):
        """Test invalid state transition raises error."""
        session = AgentSession(user_id="user123")
        session.transition_to(SessionState.SEARCHING)
        # Can't go from SEARCHING to PAYMENT_PENDING directly
        with pytest.raises(ValueError):
            session.transition_to(SessionState.PAYMENT_PENDING)

    def test_add_message(self):
        """Test adding messages to conversation history."""
        session = AgentSession(user_id="user123")
        session.add_message("user", "Hello")
        session.add_message("assistant", "Hi there!")

        assert len(session.conversation_history) == 2
        assert session.conversation_history[0]["role"] == "user"
        assert session.conversation_history[0]["content"] == "Hello"

    def test_cart_recalculate(self):
        """Test cart total calculation."""
        cart = Cart()
        cart.selected = [
            CartItem(
                product_id="1",
                merchant_id="amazon",
                merchant_product_id="B01234",
                name="iPhone 15",
                quantity=1,
                unit_price=7000000,  # 70,000 INR in paise
                total_price=7000000,
            ),
            CartItem(
                product_id="2",
                merchant_id="flipkart",
                merchant_product_id="FK1234",
                name="Case",
                quantity=2,
                unit_price=50000,  # 500 INR in paise
                total_price=100000,
            ),
        ]
        cart.recalculate()
        assert cart.subtotal == 7100000
        assert cart.total == 7100000


class TestProductModels:
    """Tests for product models."""

    def test_product_creation(self):
        """Test creating a product."""
        product = Product(
            source=ProductSource.SCRAPER,
            merchant_id="amazon",
            merchant_product_id="B01234",
            name="iPhone 15",
            price=Decimal("69999.00"),
            currency="INR",
            in_stock=True,
            url="https://amazon.in/dp/B01234",
        )
        assert product.price_paise == 6999900
        assert product.merchant_id == "amazon"

    def test_product_to_cart_item(self):
        """Test converting product to cart item."""
        product = Product(
            source=ProductSource.API,
            merchant_id="flipkart",
            merchant_product_id="FK1234",
            name="AirPods",
            price=Decimal("19999.00"),
            url="https://flipkart.com/p/FK1234",
        )
        cart_item = product.to_cart_item(quantity=2)
        assert cart_item.quantity == 2
        assert cart_item.unit_price == 1999900
        assert cart_item.total_price == 3999800

    def test_product_search_result(self):
        """Test product search result model."""
        products = [
            Product(
                source=ProductSource.SCRAPER,
                merchant_id="amazon",
                merchant_product_id="B01234",
                name="Product 1",
                price=Decimal("1000.00"),
                url="https://amazon.in/dp/B01234",
            )
        ]
        result = ProductSearchResult(
            query="test query",
            products=products,
            total_found=1,
            search_time_ms=150.0,
            source=ProductSource.SCRAPER,
            merchant_id="amazon",
        )
        assert result.total_found == 1
        assert len(result.products) == 1


class TestPaymentModels:
    """Tests for payment models."""

    def test_customer_details(self):
        """Test customer details model."""
        customer = CustomerDetails(
            name="John Doe",
            email="john@example.com",
            phone="9999999999",
            address="123 Main St",
            city="Mumbai",
            state="Maharashtra",
            postal_code="400001",
        )
        assert customer.name == "John Doe"
        assert customer.phone == "9999999999"

    def test_payment_link(self):
        """Test payment link model."""
        link = PaymentLink(
            id="plink_123",
            entity="payment_link",
            amount=7000000,
            amount_paid=0,
            currency="INR",
            status=PaymentStatus.CREATED,
            customer=CustomerDetails(
                name="John",
                email="john@example.com",
                phone="9999999999",
            ),
            notify={"sms": True, "email": True, "whatsapp": False},
            upi_link=True,
            short_url="https://rzp.io/i/test123",
            created_at=1234567890,
        )
        assert link.amount == 7000000
        assert link.status == PaymentStatus.CREATED


if __name__ == "__main__":
    pytest.main([__file__, "-v"])