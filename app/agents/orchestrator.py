"""LangGraph orchestrator for the AgentPay multi-agent system."""

import asyncio
from typing import Any, Literal
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.checkpoint.redis import RedisSaver

from app.config import get_settings
from app.database import get_redis_client
from app.models.session import AgentSession, SessionState
from app.models.payment import PaymentMethod
from app.agents.scraper_agent import get_scraper_agent
from app.agents.merchant_agent import get_merchant_agent
from app.agents.settlement_agent import get_settlement_agent
from app.services.redis_service import get_redis_service


class CheckoutSagaError(Exception):
    """Exception raised when checkout saga fails and compensation is needed."""
    def __init__(self, message: str, step: str, session_id: str, original_error: Exception | None = None):
        super().__init__(message)
        self.step = step
        self.session_id = session_id
        self.original_error = original_error


async def execute_checkout_saga(session: AgentSession, customer_data: dict[str, Any]) -> dict[str, Any]:
    """
    Execute checkout saga with compensation on failure.
    Steps: prepare_cart -> process_payment -> finalize_order
    On failure: release_cart (compensation)
    """
    merchant_agent = get_merchant_agent()
    settlement_agent = get_settlement_agent()
    redis_service = get_redis_service()

    completed_steps = []
    payment_reference = None

    try:
        # Step 1: Prepare cart (reserve inventory / create draft order)
        session.transition_to(SessionState.FULFILLING)
        session.add_message("system", "Preparing order with merchant...")

        cart_items = [
            {
                "product_id": item.product_id,
                "merchant_id": item.merchant_id,
                "merchant_product_id": item.merchant_product_id,
                "name": item.name,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
            }
            for item in session.cart.selected
        ]

        shipping_address = {
            "name": customer_data.get("name"),
            "address": customer_data.get("address"),
            "city": customer_data.get("city"),
            "state": customer_data.get("state"),
            "postal_code": customer_data.get("postal_code"),
            "phone": customer_data.get("phone"),
            "email": customer_data.get("email"),
        }

        # Use first merchant for now (could be split later)
        merchant_id = session.cart.selected[0].merchant_id if session.cart.selected else ""
        adapter = merchant_agent.get_adapter(merchant_id)

        if adapter:
            # Reserve/create order (merchant-specific)
            order_result = await adapter.place_order(cart_items, shipping_address, session.payment_reference or "")
            payment_reference = session.payment_reference
            completed_steps.append(("place_order", merchant_id, order_result))

        # Step 2: Process payment
        from app.models.payment import CustomerDetails, PaymentMethod

        customer = CustomerDetails(
            name=customer_data.get("name", "Customer"),
            email=customer_data.get("email", "customer@example.com"),
            phone=customer_data.get("phone", "9999999999"),
            address=customer_data.get("address"),
            city=customer_data.get("city"),
            state=customer_data.get("state"),
            postal_code=customer_data.get("postal_code"),
        )

        payment_link, _ = await settlement_agent.process_checkout(
            session=session,
            customer=customer,
            payment_method=PaymentMethod.UPI,
            expire_minutes=15,
        )

        completed_steps.append(("create_payment_link", payment_link.id, {"url": payment_link.short_url}))
        session.add_message("system", f"Payment link created: {payment_link.short_url}")

        # Wait for webhook to complete (payment_node creates link, webhook fulfills)
        # This function returns the payment link info; actual fulfillment happens via webhook
        return {
            "status": "payment_pending",
            "payment_link": payment_link.short_url,
            "payment_link_id": payment_link.id,
            "amount": payment_link.amount,
            "expires_at": payment_link.expires_at,
            "steps_completed": completed_steps,
        }

    except Exception as e:
        # Compensation: rollback completed steps in reverse order
        session.add_message("system", f"Checkout failed at step: {str(e)}. Initiating rollback...")

        for step_name, step_ref, step_result in reversed(completed_steps):
            try:
                if step_name == "place_order" and adapter:
                    await adapter.release_cart(cart_items, payment_reference or "")
                    session.add_message("system", f"Released cart for {step_ref}")
                elif step_name == "create_payment_link":
                    # Payment link expires automatically; could also cancel via Razorpay API
                    session.add_message("system", f"Payment link {step_ref} will expire automatically")
            except Exception as comp_error:
                session.add_message("system", f"Compensation failed for {step_name}: {comp_error}")

        # Re-raise with saga context
        raise CheckoutSagaError(
            f"Checkout saga failed: {e}",
            step=step_name if completed_steps else "unknown",
            session_id=str(session.session_id),
            original_error=e,
        ) from e


class AgentState(dict):
    """State passed through the LangGraph."""
    session: AgentSession
    current_step: str
    user_message: str | None
    agent_outputs: dict[str, Any]
    error: str | None


async def search_node(state: AgentState) -> AgentState:
    """Search for products across scraper and merchant APIs."""
    session = state["session"]
    user_message = state["user_message"] or session.intent

    session.transition_to(SessionState.SEARCHING)
    session.add_message("system", f"Searching for: {user_message}")

    # Save session state
    redis_service = get_redis_service()
    await redis_service.save_session(session)

    # Run parallel search
    scraper = await get_scraper_agent()
    merchant_agent = get_merchant_agent()

    # For MVP, use scraper on Amazon and Flipkart
    # In production, this would be configurable per user
    merchant_ids = ["amazon", "flipkart"]

    # Scraper searches
    scraper_tasks = [
        scraper.search_products(user_message, merchant_id, max_results=10)
        for merchant_id in merchant_ids
    ]
    scraper_results = await asyncio.gather(*scraper_tasks, return_exceptions=True)

    # Merchant API searches (if enabled)
    api_results = []
    if merchant_agent.list_merchants():
        api_results = await merchant_agent.search_all(
            user_message,
            merchant_ids=merchant_ids,
            max_results=10,
        )

    # Merge and deduplicate results
    all_products = []
    seen_ids = set()

    for result in scraper_results:
        if isinstance(result, Exception):
            continue
        for product in result.products:
            key = f"{product.merchant_id}:{product.merchant_product_id}"
            if key not in seen_ids:
                seen_ids.add(key)
                all_products.append(product)

    for result in api_results:
        for product in result.products:
            key = f"{product.merchant_id}:{product.merchant_product_id}"
            if key not in seen_ids:
                seen_ids.add(key)
                all_products.append(product)

    # Store candidates in cart
    session.cart.candidates = [p.to_cart_item() for p in all_products[:20]]
    session.add_message("assistant", f"Found {len(all_products)} products across {len(merchant_ids)} merchants")

    # Save session
    await redis_service.save_session(session)

    state["session"] = session
    state["current_step"] = "search"
    state["agent_outputs"]["search"] = {
        "products_found": len(all_products),
        "merchants_searched": merchant_ids,
    }

    return state


async def verify_node(state: AgentState) -> AgentState:
    """Verify inventory for top candidates."""
    session = state["session"]

    session.transition_to(SessionState.VERIFYING)

    if not session.cart.candidates:
        state["error"] = "No products found to verify"
        return state

    # Get unique merchant/product pairs for verification
    product_ids_by_merchant: dict[str, list[str]] = {}
    for item in session.cart.candidates[:10]:  # Verify top 10
        if item.merchant_id not in product_ids_by_merchant:
            product_ids_by_merchant[item.merchant_id] = []
        product_ids_by_merchant[item.merchant_id].append(item.merchant_product_id)

    # Verify inventory via merchant agent
    merchant_agent = get_merchant_agent()
    inventory_results = await merchant_agent.verify_inventory(product_ids_by_merchant)

    # Update candidate stock status
    for merchant_id, results in inventory_results.items():
        for inv_result in results:
            for candidate in session.cart.candidates:
                if (candidate.merchant_id == merchant_id and
                    candidate.merchant_product_id == inv_result.merchant_product_id):
                    candidate.in_stock = inv_result.in_stock

    # Filter to in-stock only
    in_stock_candidates = [c for c in session.cart.candidates if c.in_stock]
    session.add_message("assistant", f"{len(in_stock_candidates)} products in stock")

    # Save session
    redis_service = get_redis_service()
    await redis_service.save_session(session)

    state["session"] = session
    state["current_step"] = "verify"
    state["agent_outputs"]["verify"] = {
        "verified": len(session.cart.candidates),
        "in_stock": len(in_stock_candidates),
    }

    return state


async def negotiate_node(state: AgentState) -> AgentState:
    """Apply discounts, check coupons, negotiate prices."""
    session = state["session"]

    session.transition_to(SessionState.NEGOTIATING)

    # For MVP: simple coupon checking
    # In production: integrate with coupon APIs, price history, bulk discounts
    from app.models.session import NegotiationStep

    negotiation_log = []

    for item in session.cart.selected:
        if not item.in_stock:
            continue

        # Check for available coupons (mock)
        original_price = item.unit_price
        negotiated_price = original_price

        # Mock: 5% off for first-time buyers
        step = NegotiationStep(
            step=len(negotiation_log) + 1,
            action="first_time_discount",
            merchant_id=item.merchant_id,
            product_id=item.product_id,
            original_price=original_price,
            negotiated_price=int(original_price * 0.95),
            success=True,
            details="Applied 5% first-time buyer discount",
        )
        negotiation_log.append(step)
        item.unit_price = int(original_price * 0.95)
        item.total_price = item.unit_price * item.quantity

    session.negotiation_log.extend(negotiation_log)
    session.cart.recalculate()

    session.add_message("assistant", f"Negotiated total: ₹{session.cart.total / 100:.2f}")

    # Save session
    redis_service = get_redis_service()
    await redis_service.save_session(session)

    state["session"] = session
    state["current_step"] = "negotiate"
    state["agent_outputs"]["negotiate"] = {
        "steps": len(negotiation_log),
        "total_after_discount": session.cart.total,
    }

    return state


async def payment_node(state: AgentState) -> AgentState:
    """Generate payment link only. Order placement happens via webhook after payment confirmation."""
    session = state["session"]

    session.transition_to(SessionState.PAYMENT_PENDING)

    if not session.cart.selected:
        state["error"] = "No items selected for payment"
        return state

    # Get customer details from session metadata or user profile
    customer_data = session.metadata.get("customer", {})
    from app.models.payment import CustomerDetails, NotifyConfig, PaymentMethod

    customer = CustomerDetails(
        name=customer_data.get("name", "Customer"),
        email=customer_data.get("email", "customer@example.com"),
        phone=customer_data.get("phone", "9999999999"),
        address=customer_data.get("address"),
        city=customer_data.get("city"),
        state=customer_data.get("state"),
        postal_code=customer_data.get("postal_code"),
    )

    # Generate payment link only (no order placement yet)
    settlement = get_settlement_agent()
    payment_link, _ = await settlement.process_checkout(
        session=session,
        customer=customer,
        payment_method=PaymentMethod.UPI,
        expire_minutes=15,
    )

    session.add_message("assistant", f"Payment link created: {payment_link.short_url}")

    # Save session
    redis_service = get_redis_service()
    await redis_service.save_session(session)

    state["session"] = session
    state["current_step"] = "payment"
    state["agent_outputs"]["payment"] = {
        "payment_link_id": payment_link.id,
        "payment_url": payment_link.short_url,
        "amount": payment_link.amount,
        "expires_at": payment_link.expires_at,
    }

    return state


async def fulfill_node(state: AgentState) -> AgentState:
    """
    Trigger order fulfillment - ONLY called from webhook handler, not from graph flow.
    Graph routes payment -> confirm; webhook calls trigger_fulfillment directly.
    """
    session = state["session"]

    # State transition to FULFILLING
    if session.state != SessionState.FULFILLING:
        session.transition_to(SessionState.FULFILLING)

    settlement = get_settlement_agent()

    # Get payment action from webhook (stored in session metadata by webhook handler)
    payment_action = session.metadata.get("webhook_action", {
        "action": "fulfill",
        "payment_id": "mock_payment_id",
    })

    fulfillment_result = await settlement.trigger_fulfillment(session, payment_action)

    session.add_message("assistant", f"Order confirmed: {fulfillment_result['order_id']}")

    # Save session
    redis_service = get_redis_service()
    await redis_service.save_session(session)

    state["session"] = session
    state["current_step"] = "fulfill"
    state["agent_outputs"]["fulfill"] = fulfillment_result

    return state


async def confirm_node(state: AgentState) -> AgentState:
    """Final confirmation to user."""
    session = state["session"]

    session.transition_to(SessionState.COMPLETED)

    fulfillment = session.fulfillment_status
    if fulfillment:
        message = (
            f"✅ Order confirmed!\n"
            f"Order ID: {fulfillment.order_id}\n"
            f"Status: {fulfillment.status}\n"
            f"Total: ₹{session.cart.total / 100:.2f}"
        )
        if fulfillment.tracking_url:
            message += f"\nTracking: {fulfillment.tracking_url}"
    else:
        message = "Order completed successfully!"

    session.add_message("assistant", message)

    # Save session
    redis_service = get_redis_service()
    await redis_service.save_session(session)

    state["session"] = session
    state["current_step"] = "confirm"
    state["agent_outputs"]["confirm"] = {"message": message}

    return state


def route_after_search(state: AgentState) -> Literal["verify", "failed"]:
    """Route after search based on results."""
    if state.get("error"):
        return "failed"
    session = state["session"]
    if not session.cart.candidates:
        return "failed"
    return "verify"


def route_after_verify(state: AgentState) -> Literal["negotiate", "failed"]:
    """Route after verification based on stock."""
    if state.get("error"):
        return "failed"
    session = state["session"]
    in_stock = [c for c in session.cart.candidates if c.in_stock]
    if not in_stock:
        return "failed"
    return "negotiate"


def route_after_negotiate(state: AgentState) -> Literal["payment", "failed"]:
    """Route after negotiation."""
    if state.get("error"):
        return "failed"
    session = state["session"]
    if not session.cart.selected:
        # User hasn't selected items yet - wait for user input
        return "payment"  # Will show payment options
    return "payment"


def route_after_payment(state: AgentState) -> Literal["fulfill", "confirm", "failed"]:
    """Route after payment."""
    if state.get("error"):
        return "failed"
    session = state["session"]
    # Payment link created - go to confirm to show user the payment link
    # Fulfillment happens asynchronously via webhook after payment succeeds
    return "confirm"


# Build the graph
def build_orchestrator() -> StateGraph:
    """Build and compile the LangGraph orchestrator."""
    graph = StateGraph(AgentState)

    # Add nodes
    graph.add_node("search", search_node)
    graph.add_node("verify", verify_node)
    graph.add_node("negotiate", negotiate_node)
    graph.add_node("payment", payment_node)
    graph.add_node("fulfill", fulfill_node)
    graph.add_node("confirm", confirm_node)

    # Add edges
    graph.add_edge(START, "search")
    graph.add_conditional_edges("search", route_after_search)
    graph.add_conditional_edges("verify", route_after_verify)
    graph.add_conditional_edges("negotiate", route_after_negotiate)
    graph.add_conditional_edges("payment", route_after_payment)
    graph.add_edge("fulfill", "confirm")
    graph.add_edge("confirm", END)

    # Compile with Redis checkpointer
    redis_client = get_redis_client()
    checkpointer = RedisSaver(redis_client)

    return graph.compile(checkpointer=checkpointer)


# Global orchestrator instance
_orchestrator = None


def get_orchestrator():
    """Get or create the global orchestrator instance."""
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = build_orchestrator()
    return _orchestrator