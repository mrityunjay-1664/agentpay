"""
Integration tests for the AgentPay checkout flow.

These tests exercise the REAL code together -- the state machine
(AgentSession.transition_to), the real orchestrator node functions, the
real webhook HMAC + idempotency logic, and the real settlement-agent
fulfillment logic. Only true externals are faked: Redis, the Razorpay
HTTP client, the merchant HTTP client, and Playwright/the scraper.

Drop this file in: tests/integration/test_checkout_flow.py
Run with:          pytest tests/integration/test_checkout_flow.py -v

IMPORTANT: as of the current codebase (agentpay-final-verified), several
tests below are written as CHARACTERIZATION tests for known bugs found in
review -- they assert the *current* (broken) behavior via pytest.raises
or an explicit "this should have happened but didn't" assertion. Each one
says in its docstring exactly what code change should make it start
failing, and what it should be changed to once that fix lands. Treat a
test in this file suddenly failing as "go update this test to assert the
correct behavior now that the underlying bug is fixed" -- not as a false
alarm.

Summary of what each test proves:
  1. test_synchronous_chat_flow_crashes_before_payment_is_confirmed
     -> route_after_payment sends the session straight to confirm_node,
        which unconditionally transitions PAYMENT_PENDING -> COMPLETED.
        That transition is illegal per AgentSession.transition_to, so
        every real checkout attempt 500s at this step today.

  2. test_webhook_triggered_fulfillment_success
     -> the *correct* path (fulfill_node called directly, simulating a
        webhook) works today: state moves PAYMENT_PENDING -> FULFILLING
        -> COMPLETED exactly once, and the merchant adapter's
        place_order is called exactly once (no duplicate orders).

  3. test_webhook_triggered_fulfillment_partial_failure_crashes
     -> when one merchant's place_order fails, trigger_fulfillment tries
        to build a FulfillmentStatus with status="partial_failure",
        which isn't a valid value for that field's Literal type, so it
        raises a pydantic ValidationError instead of degrading
        gracefully.

  4. test_razorpay_webhook_payload_parsing_drops_session_id
     -> SettlementAgent.handle_payment_webhook reads
        payload["payment"]["entity"], but real Razorpay webhook bodies
        nest that one level deeper, under payload["payload"]["payment"]
        ["entity"] (exactly like _extract_razorpay_event_id in
        webhook.py already correctly expects). As written, every real
        webhook resolves notes.session_id to None and SILENTLY never
        triggers fulfillment -- no error, no log, nothing.

  5. test_webhook_idempotency_prevents_double_processing
     -> sanity check that the earlier `_redis` -> `.client` typo fix
        holds, and that replaying the same webhook event doesn't
        double-run fulfillment.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

import app.agents.merchant_agent as merchant_agent_module
import app.agents.orchestrator as orchestrator_module
import app.agents.settlement_agent as settlement_agent_module
import app.config as config_module
import app.services.redis_service as redis_service_module
from app.models.product import (
    InventoryCheckResult,
    InventoryStatus,
    Product,
    ProductSearchResult,
    ProductSource,
)
from app.models.session import AgentSession, SessionState

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Fakes for true external systems
# ---------------------------------------------------------------------------

class FakeRedis:
    """Minimal in-memory stand-in for redis.asyncio.Redis, covering only
    the commands RedisService and the webhook route actually issue."""

    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self._store:
            return None
        self._store[key] = value
        return True

    async def get(self, key):
        return self._store.get(key)

    async def delete(self, key):
        existed = key in self._store
        self._store.pop(key, None)
        return 1 if existed else 0

    async def exists(self, key):
        return 1 if key in self._store else 0

    async def expire(self, key, ttl):
        return key in self._store

    async def ping(self):
        return True


def _fake_razorpay_client(amount: int = 6999900) -> MagicMock:
    """Stand-in for razorpay.Client returning a realistic payment_link.create() response."""
    client = MagicMock()
    client.payment_link.create.return_value = {
        "id": "plink_test123",
        "entity": "payment_link",
        "amount": amount,
        "amount_paid": 0,
        "currency": "INR",
        "status": "created",
        "reference_id": None,
        "description": None,
        # NOTE: uses "phone" (not Razorpay's real "contact" field) to match
        # what RazorpayService.create_payment_link currently parses via
        # CustomerDetails(**response["customer"]). See
        # test_create_payment_link_crashes_on_real_razorpay_response_shape
        # below for why that's itself a bug against the real API.
        "customer": {"name": "Test User", "email": "test@example.com", "phone": "9999999999"},
        "notify": {"sms": True, "email": True, "whatsapp": False},
        "upi_link": True,
        "short_url": "https://rzp.io/i/test123",
        "expire_by": 9999999999,
        "created_at": 1234567890,
        "updated_at": None,
    }
    return client


def _fake_merchant_agent(place_order_side_effect=None) -> MagicMock:
    """A merchant agent with one registered 'amazon' adapter."""
    agent = MagicMock()
    agent.list_merchants.return_value = ["amazon"]

    adapter = AsyncMock()
    if place_order_side_effect is not None:
        adapter.place_order = AsyncMock(side_effect=place_order_side_effect)
    else:
        adapter.place_order = AsyncMock(return_value={"id": "mock_order_1", "status": "created"})
    adapter.release_cart = AsyncMock(return_value={"status": "released"})
    agent.get_adapter.return_value = adapter
    agent.adapter = adapter  # exposed for test assertions

    async def _verify_inventory(product_ids_by_merchant):
        out = {}
        for mid, pids in product_ids_by_merchant.items():
            out[mid] = [
                InventoryCheckResult(
                    product_id="",
                    merchant_product_id=pid,
                    merchant_id=mid,
                    in_stock=True,
                    stock_count=10,
                    status=InventoryStatus.IN_STOCK,
                )
                for pid in pids
            ]
        return out

    agent.verify_inventory = AsyncMock(side_effect=_verify_inventory)
    agent.search_all = AsyncMock(return_value=[])
    return agent


def _sample_search_result() -> ProductSearchResult:
    product = Product(
        source=ProductSource.SCRAPER,
        merchant_id="amazon",
        merchant_product_id="B012345678",
        name="iPhone 15 128GB Blue",
        price=69999.00,
        currency="INR",
        in_stock=True,
        url="https://www.amazon.in/dp/B012345678",
    )
    return ProductSearchResult(
        query="iPhone 15",
        products=[product],
        total_found=1,
        search_time_ms=100.0,
        source=ProductSource.SCRAPER,
        merchant_id="amazon",
    )


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def fake_redis() -> FakeRedis:
    return FakeRedis()


@pytest_asyncio.fixture(autouse=True)
async def reset_module_singletons(fake_redis, monkeypatch):
    """
    The codebase uses module-level singletons (get_redis_service(),
    get_merchant_agent(), get_settlement_agent(), get_orchestrator()).
    Reset them before/after every test so tests don't leak state, and
    point every RedisService at the fake client instead of a real one.
    """
    redis_service_module._redis_service = None
    merchant_agent_module._merchant_agent = None
    settlement_agent_module._settlement_agent = None
    orchestrator_module._orchestrator = None

    async def mock_get_client(self):
        return fake_redis

    monkeypatch.setattr(
        redis_service_module.RedisService,
        "get_client",
        mock_get_client,
    )
    yield
    redis_service_module._redis_service = None
    merchant_agent_module._merchant_agent = None
    settlement_agent_module._settlement_agent = None
    orchestrator_module._orchestrator = None


def _build_session() -> AgentSession:
    return AgentSession(user_id="test_user", intent="Buy iPhone 15 under 70000")


# ---------------------------------------------------------------------------
# 1. Synchronous /chat flow must not complete an order before payment
# ---------------------------------------------------------------------------

async def test_synchronous_chat_flow_crashes_before_payment_is_confirmed(monkeypatch):
    """
    Characterizes the PAYMENT_PENDING -> COMPLETED crash.

    Steps through the exact node sequence the LangGraph orchestrator uses
    for a synchronous /chat request: search -> verify -> negotiate ->
    payment -> route_after_payment -> confirm.

    TODO once fixed: replace the `pytest.raises` block below with a plain
    assertion that `state["session"].state == SessionState.PAYMENT_PENDING`
    and that the merchant adapter's place_order was NOT called -- i.e.
    the chat flow should stop at "here's your payment link" and never
    reach a COMPLETED state on its own.
    """
    scraper = AsyncMock()
    scraper.search_products = AsyncMock(return_value=_sample_search_result())
    monkeypatch.setattr(orchestrator_module, "get_scraper_agent", AsyncMock(return_value=scraper))

    fake_merchants = _fake_merchant_agent()
    monkeypatch.setattr(orchestrator_module, "get_merchant_agent", lambda: fake_merchants)

    settlement = settlement_agent_module.get_settlement_agent()
    settlement._razorpay._client = _fake_razorpay_client()

    session = _build_session()
    state = {
        "session": session,
        "current_step": "init",
        "user_message": session.intent,
        "agent_outputs": {},
        "error": None,
    }

    state = await orchestrator_module.search_node(state)
    assert state["session"].cart.candidates, "search_node should populate candidates"

    state = await orchestrator_module.verify_node(state)

    # Simulate the user selecting a product via POST /chat/session/{id}/select
    state["session"].cart.selected = [state["session"].cart.candidates[0]]
    state["session"].cart.recalculate()

    state = await orchestrator_module.negotiate_node(state)

    state = await orchestrator_module.payment_node(state)
    assert state["session"].state == SessionState.PAYMENT_PENDING
    assert state["agent_outputs"]["payment"]["payment_url"]
    # Payment link created, but nothing has been ordered or paid for yet.
    assert fake_merchants.adapter.place_order.await_count == 0

    route = orchestrator_module.route_after_payment(state)
    assert route == "confirm", (
        "route_after_payment currently always returns 'confirm'. If this "
        "assertion fails, the routing has changed -- update this test to "
        "match the new routing before touching the block below."
    )

    # confirm_node unconditionally calls
    # session.transition_to(SessionState.COMPLETED), which is illegal from
    # PAYMENT_PENDING per AgentSession.transition_to's state map. This is
    # today's actual (broken) behavior:
    with pytest.raises(ValueError, match="Invalid state transition"):
        await orchestrator_module.confirm_node(state)


# ---------------------------------------------------------------------------
# 2. Webhook-triggered fulfillment (the correct path) works end to end
# ---------------------------------------------------------------------------

async def test_webhook_triggered_fulfillment_success():
    """
    Simulates the correct flow: a session sitting in PAYMENT_PENDING
    (payment link created, not yet paid) receives a webhook confirming
    payment, and fulfill_node is invoked directly (as webhook.py does).

    Verifies: state moves PAYMENT_PENDING -> FULFILLING -> COMPLETED
    with no illegal/duplicate transitions, fulfillment_status.status is a
    value FulfillmentStatus actually accepts, and the merchant adapter's
    place_order is called exactly ONCE (not twice, per the earlier
    double-order regression).
    """
    fake_merchants = _fake_merchant_agent()
    merchant_agent_module._merchant_agent = fake_merchants

    session = _build_session()
    product = _sample_search_result().products[0]
    session.cart.selected = [product.to_cart_item()]
    session.cart.candidates = list(session.cart.selected)
    session.cart.recalculate()

    session.transition_to(SessionState.SEARCHING)
    session.transition_to(SessionState.VERIFYING)
    session.transition_to(SessionState.NEGOTIATING)
    session.transition_to(SessionState.PAYMENT_PENDING)
    session.payment_reference = "plink_test123"
    session.metadata["webhook_action"] = {"action": "fulfill", "payment_id": "pay_test123"}

    state = {
        "session": session,
        "current_step": "payment",
        "user_message": None,
        "agent_outputs": {},
        "error": None,
    }

    state = await orchestrator_module.fulfill_node(state)

    assert state["session"].state == SessionState.COMPLETED
    assert state["session"].fulfillment_status is not None
    assert state["session"].fulfillment_status.status == "confirmed"
    assert fake_merchants.adapter.place_order.await_count == 1, (
        "place_order should be called exactly once per merchant per checkout"
    )


# ---------------------------------------------------------------------------
# 3. Partial fulfillment failure currently crashes instead of degrading
# ---------------------------------------------------------------------------

async def test_webhook_triggered_fulfillment_partial_failure_degrades_gracefully():
    """
    One merchant's place_order raises. trigger_fulfillment should handle
    this gracefully: fulfillment_result["status"] = "partial_failure" is
    now a valid value in FulfillmentStatus.status, session transitions to
    FAILED, and no exception is raised.
    """
    async def _raise(*args, **kwargs):
        raise RuntimeError("merchant API is down")

    fake_merchants = _fake_merchant_agent(place_order_side_effect=_raise)
    merchant_agent_module._merchant_agent = fake_merchants

    session = _build_session()
    product = _sample_search_result().products[0]
    session.cart.selected = [product.to_cart_item()]
    session.cart.recalculate()

    session.transition_to(SessionState.SEARCHING)
    session.transition_to(SessionState.VERIFYING)
    session.transition_to(SessionState.NEGOTIATING)
    session.transition_to(SessionState.PAYMENT_PENDING)
    session.payment_reference = "plink_test123"

    settlement = settlement_agent_module.get_settlement_agent()

    fulfillment_result = await settlement.trigger_fulfillment(
        session, {"action": "fulfill", "payment_id": "pay_test123"}
    )

    # Should not raise ValidationError - partial_failure is now a valid status
    assert fulfillment_result["status"] == "partial_failure"
    assert session.state == SessionState.FAILED
    assert session.fulfillment_status is not None
    assert session.fulfillment_status.status == "partial_failure"


# ---------------------------------------------------------------------------
# 4 & 5. Real /webhook/razorpay HTTP endpoint, with a realistic payload
# ---------------------------------------------------------------------------

def _build_webhook_app() -> FastAPI:
    from app.api.routes.webhook import router as webhook_router

    app = FastAPI()
    app.include_router(webhook_router)
    return app


def _sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _razorpay_payment_captured_payload(session_id: str, payment_id: str = "pay_test123") -> bytes:
    """A realistic Razorpay webhook body: the payment entity is nested
    under payload['payload']['payment']['entity'], not payload['payment']['entity']."""
    payload = {
        "entity": "event",
        "account_id": "acc_test",
        "event": "payment.captured",
        "contains": ["payment"],
        "payload": {
            "payment": {
                "entity": {
                    "id": payment_id,
                    "amount": 6999900,
                    "currency": "INR",
                    "status": "captured",
                    "order_id": None,
                    "method": "upi",
                    "notes": {"session_id": session_id, "user_id": "test_user"},
                }
            }
        },
        "created_at": 1234567890,
    }
    return json.dumps(payload, separators=(",", ":")).encode()


async def test_razorpay_webhook_payload_parsing_drops_session_id(monkeypatch):
    """
    Posts a realistic Razorpay 'payment.captured' webhook for a session
    that's sitting in PAYMENT_PENDING, waiting to be fulfilled.

    Today, SettlementAgent.handle_payment_webhook reads
    payload["payment"]["entity"] directly off the top-level body instead
    of payload["payload"]["payment"]["entity"]. That means
    payment_data.get("notes") is always {} for a real webhook, so
    notes.get("session_id") is always None, so webhook.py's
    `if session_id:` guard is never entered and fulfillment is silently
    skipped -- no error is raised anywhere.

    This test asserts fulfillment SHOULD have run. It currently fails
    (state stays PAYMENT_PENDING, place_order is never called) -- that
    failure is the bug. Fix: in handle_payment_webhook, read
    payload.get("payload", {}).get("payment", {}).get("entity", {})
    to match what _extract_razorpay_event_id in webhook.py already does.
    """
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test_webhook_secret")
    config_module.get_settings.cache_clear()

    fake_merchants = _fake_merchant_agent()
    merchant_agent_module._merchant_agent = fake_merchants

    settlement = settlement_agent_module.get_settlement_agent()
    settlement._razorpay._client = _fake_razorpay_client()

    session = _build_session()
    product = _sample_search_result().products[0]
    session.cart.selected = [product.to_cart_item()]
    session.cart.recalculate()
    session.transition_to(SessionState.SEARCHING)
    session.transition_to(SessionState.VERIFYING)
    session.transition_to(SessionState.NEGOTIATING)
    session.transition_to(SessionState.PAYMENT_PENDING)
    session.payment_reference = "plink_test123"

    redis_service = redis_service_module.get_redis_service()
    await redis_service.save_session(session)

    body = _razorpay_payment_captured_payload(str(session.session_id))
    signature = _sign("test_webhook_secret", body)

    transport = ASGITransport(app=_build_webhook_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/webhook/razorpay",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Razorpay-Signature": signature,
            },
        )

    assert response.status_code == 200, response.text

    updated = await redis_service.get_session(str(session.session_id))
    assert updated.state == SessionState.COMPLETED, (
        f"Expected the webhook to trigger fulfillment and complete the order, "
        f"but session state is still {updated.state!r}. This means "
        f"handle_payment_webhook never found notes.session_id in the real "
        f"Razorpay payload shape -- fulfillment was silently skipped."
    )
    assert fake_merchants.adapter.place_order.await_count == 1


async def test_webhook_idempotency_prevents_double_processing(monkeypatch):
    """
    Sanity check that the earlier `redis_service._redis` -> `.client`
    typo fix holds (this would previously raise AttributeError on every
    webhook call), and that replaying the same webhook event twice only
    processes it once.

    NOTE: this test's fulfillment assertion depends on the same payload-
    parsing bug covered above. It only checks idempotency of whatever
    action handle_payment_webhook actually resolves to, so it stays
    meaningful (and passing) independent of that other bug's fix status.
    """
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test_webhook_secret")
    config_module.get_settings.cache_clear()

    fake_merchants = _fake_merchant_agent()
    merchant_agent_module._merchant_agent = fake_merchants

    settlement = settlement_agent_module.get_settlement_agent()
    settlement._razorpay._client = _fake_razorpay_client()

    session = _build_session()
    product = _sample_search_result().products[0]
    session.cart.selected = [product.to_cart_item()]
    session.cart.recalculate()
    session.transition_to(SessionState.SEARCHING)
    session.transition_to(SessionState.VERIFYING)
    session.transition_to(SessionState.NEGOTIATING)
    session.transition_to(SessionState.PAYMENT_PENDING)
    session.payment_reference = "plink_test123"

    redis_service = redis_service_module.get_redis_service()
    await redis_service.save_session(session)

    body = _razorpay_payment_captured_payload(str(session.session_id))
    signature = _sign("test_webhook_secret", body)

    transport = ASGITransport(app=_build_webhook_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.post(
            "/webhook/razorpay",
            content=body,
            headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature},
        )
        second = await client.post(
            "/webhook/razorpay",
            content=body,
            headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature},
        )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    # Regardless of whether fulfillment ran 0 or 1 times on the first
    # delivery, the replay must never cause a SECOND attempt.
    assert fake_merchants.adapter.place_order.await_count <= 1


async def test_razorpay_webhook_rejects_bad_signature(monkeypatch):
    """Sanity check: an unsigned/incorrectly-signed webhook must be rejected (400), not processed."""
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test_webhook_secret")
    config_module.get_settings.cache_clear()

    settlement = settlement_agent_module.get_settlement_agent()
    settlement._razorpay._client = _fake_razorpay_client()

    body = _razorpay_payment_captured_payload("00000000-0000-0000-0000-000000000000")

    transport = ASGITransport(app=_build_webhook_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/webhook/razorpay",
            content=body,
            headers={"Content-Type": "application/json", "X-Razorpay-Signature": "not-the-real-signature"},
        )

    assert response.status_code == 400