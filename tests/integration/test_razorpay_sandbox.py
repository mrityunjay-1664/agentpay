"""
Real Razorpay sandbox integration tests.

These tests run against the actual Razorpay sandbox environment.
Requires:
- RAZORPAY_SANDBOX_KEY_ID
- RAZORPAY_SANDBOX_KEY_SECRET
- RAZORPAY_SANDBOX_WEBHOOK_SECRET

Set these in your environment or .env file before running.

Run with: pytest tests/integration/test_razorpay_sandbox.py -v -s
"""

import os
import pytest
import pytest_asyncio
from uuid import uuid4

from app.config import get_settings
from app.models.payment import CustomerDetails, PaymentMethod, NotifyConfig
from app.models.session import AgentSession, SessionState
from app.services.razorpay_client import RazorpayClient
from app.services.idempotency import get_idempotency_service


# Skip these tests if sandbox credentials are not set
pytestmark = pytest.mark.skipif(
    not os.getenv("RAZORPAY_SANDBOX_KEY_ID") or not os.getenv("RAZORPAY_SANDBOX_KEY_SECRET"),
    reason="Razorpay sandbox credentials not configured"
)


@pytest.fixture
def sandbox_credentials():
    """Verify sandbox credentials are available."""
    return {
        "key_id": os.getenv("RAZORPAY_SANDBOX_KEY_ID"),
        "key_secret": os.getenv("RAZORPAY_SANDBOX_KEY_SECRET"),
        "webhook_secret": os.getenv("RAZORPAY_SANDBOX_WEBHOOK_SECRET"),
    }


@pytest.fixture
def sample_session():
    """Create a sample session for testing."""
    session = AgentSession(
        user_id="test_user_sandbox",
        intent="Test payment in sandbox",
    )
    session.cart.selected = [
        type('CartItem', (), {
            'product_id': str(uuid4()),
            'merchant_id': 'demo',
            'merchant_product_id': 'DEMO-0-0',
            'name': 'Test Product',
            'quantity': 1,
            'unit_price': 10000,  # ₹100
        })()
    ]
    session.cart.recalculate()
    session.transition_to(SessionState.SEARCHING)
    session.transition_to(SessionState.VERIFYING)
    session.transition_to(SessionState.NEGOTIATING)
    session.transition_to(SessionState.PAYMENT_PENDING)
    session.payment_reference = "plink_test_sandbox"
    return session


@pytest.fixture
def customer_details():
    """Sample customer details for testing."""
    return CustomerDetails(
        name="Test User",
        email="test@example.com",
        phone="9999999999",
        address="123 Test Street",
        city="Mumbai",
        state="Maharashtra",
        postal_code="400001",
    )


@pytest.mark.asyncio
async def test_create_payment_link_sandbox(sample_session, customer_details):
    """Test creating a payment link in Razorpay sandbox."""
    # Enable sandbox mode
    settings = get_settings()
    settings.razorpay_sandbox = True

    razorpay = RazorpayClient()

    try:
        payment_link, payment_session = await razorpay.create_payment_link(
            session=sample_session,
            customer=customer_details,
            amount=10000,  # ₹100
            currency="INR",
            expire_minutes=15,
        )

        assert payment_link is not None
        assert payment_link.id.startswith("plink_")
        assert payment_link.amount == 10000
        assert payment_link.currency == "INR"
        assert payment_link.status.value == "created"
        assert payment_link.short_url.startswith("https://rzp.io/i/")
        assert payment_link.upi_link is True

        assert payment_session is not None
        assert payment_session.payment_link_id == payment_link.id
        assert payment_session.amount == 10000

        print(f"✅ Payment link created: {payment_link.short_url}")
        print(f"   Payment link ID: {payment_link.id}")
        print(f"   Amount: ₹{payment_link.amount / 100}")

    finally:
        await razorpay.close()


@pytest.mark.asyncio
async def test_create_upi_mandate_sandbox(sample_session, customer_details):
    """Test creating a UPI mandate in Razorpay sandbox."""
    settings = get_settings()
    settings.razorpay_sandbox = True

    razorpay = RazorpayClient()

    try:
        mandate, payment_session = await razorpay.create_upi_mandate(
            session=sample_session,
            customer=customer_details,
            amount=5000,  # ₹50/month
            frequency="monthly",
            max_amount=10000,  # Max ₹100/month
        )

        assert mandate is not None
        assert mandate.id.startswith("mandate_")
        assert mandate.amount == 5000
        assert mandate.currency == "INR"
        assert mandate.frequency.value == "monthly"
        assert mandate.max_amount == 10000

        print(f"✅ UPI mandate created: {mandate.id}")
        print(f"   Amount: ₹{mandate.amount / 100}/month")
        print(f"   Max amount: ₹{mandate.max_amount / 100}/month")

    finally:
        await razorpay.close()


@pytest.mark.asyncio
async def test_payment_link_idempotency(sample_session, customer_details):
    """Test that creating the same payment link twice returns the same result (idempotency)."""
    settings = get_settings()
    settings.razorpay_sandbox = True

    razorpay = RazorpayClient()

    try:
        # First creation
        link1, session1 = await razorpay.create_payment_link(
            session=sample_session,
            customer=customer_details,
            amount=10000,
        )

        # Second creation with same session (should be idempotent)
        link2, session2 = await razorpay.create_payment_link(
            session=sample_session,
            customer=customer_details,
            amount=10000,
        )

        # Should return the same payment link
        assert link1.id == link2.id
        assert link1.short_url == link2.short_url

        print(f"✅ Idempotency verified: {link1.id}")

    finally:
        await razorpay.close()


@pytest.mark.asyncio
async def test_webhook_signature_verification():
    """Test webhook signature verification with real sandbox secret."""
    webhook_secret = os.getenv("RAZORPAY_SANDBOX_WEBHOOK_SECRET")
    if not webhook_secret:
        pytest.skip("RAZORPAY_SANDBOX_WEBHOOK_SECRET not set")

    settings = get_settings()
    settings.razorpay_sandbox = True
    settings.razorpay_sandbox_webhook_secret = webhook_secret

    razorpay = RazorpayClient()

    # Create a test payload
    import json
    payload = {
        "entity": "event",
        "account_id": "acc_test",
        "event": "payment.captured",
        "contains": ["payment"],
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_test123",
                    "amount": 10000,
                    "currency": "INR",
                    "status": "captured",
                    "order_id": None,
                    "method": "upi",
                    "notes": {"session_id": "test_session", "user_id": "test_user"},
                }
            }
        },
        "created_at": 1234567890,
    }

    body = json.dumps(payload, separators=(",", ":")).encode()
    import hmac
    import hashlib
    signature = hmac.new(webhook_secret.encode(), body, hashlib.sha256).hexdigest()

    # Verify signature
    is_valid = razorpay.verify_webhook_signature(body, signature)
    assert is_valid is True

    # Test with invalid signature
    is_valid = razorpay.verify_webhook_signature(body, "invalid_signature")
    assert is_valid is False

    print("✅ Webhook signature verification works correctly")


@pytest.mark.asyncio
async def test_fetch_payment_sandbox():
    """Test fetching a payment from sandbox (requires a real payment ID)."""
    payment_id = os.getenv("RAZORPAY_TEST_PAYMENT_ID")
    if not payment_id:
        pytest.skip("RAZORPAY_TEST_PAYMENT_ID not set")

    settings = get_settings()
    settings.razorpay_sandbox = True

    razorpay = RazorpayClient()

    try:
        payment = await razorpay.fetch_payment(payment_id)
        assert payment is not None
        assert payment["id"] == payment_id
        print(f"✅ Fetched payment: {payment['id']} - Status: {payment.get('status')}")
    finally:
        await razorpay.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])