"""Webhook routes for payment callbacks."""

import hashlib
import hmac
import json
import time
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel

from app.config import get_settings
from app.models.session import AgentSession, SessionState
from app.agents.settlement_agent import get_settlement_agent
from app.services.redis_service import get_redis_service
from app.constants import IDEMPOTENCY_TTL_SECONDS


router = APIRouter(prefix="/webhook", tags=["webhook"])


class WebhookResponse(BaseModel):
    """Standard webhook response."""

    received: bool = True


async def _check_and_mark_idempotency(redis_service, event_id: str) -> bool:
    """
    Check if event was already processed and mark it.
    Returns True if event is new (should process), False if duplicate.
    """
    key = f"webhook:idempotency:{event_id}"
    # Use SET NX for atomic check-and-set
    client = await redis_service.get_client()
    result = await client.set(key, "1", nx=True, ex=IDEMPOTENCY_TTL_SECONDS)
    return result is True


def _extract_razorpay_event_id(payload: dict[str, Any]) -> str:
    """Extract unique event ID from Razorpay webhook payload."""
    # Razorpay includes event ID in different places depending on event type
    entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
    if not entity:
        entity = payload.get("payload", {}).get("payment_link", {}).get("entity", {})
    if not entity:
        entity = payload.get("payload", {}).get("mandate", {}).get("entity", {})
    if not entity:
        entity = payload.get("payload", {}).get("refund", {}).get("entity", {})

    event_id = entity.get("id")
    if event_id:
        return f"rzp_{event_id}"

    # Fallback: hash the entire payload for deduplication
    payload_str = json.dumps(payload, sort_keys=True)
    return f"rzp_hash_{hashlib.sha256(payload_str.encode()).hexdigest()[:16]}"


@router.post("/razorpay", response_model=WebhookResponse)
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: str = Header(..., alias="X-Razorpay-Signature"),
    redis_service=Depends(get_redis_service),
) -> WebhookResponse:
    """
    Handle Razorpay webhook events.
    Verifies HMAC signature and enforces idempotency.
    """
    settings = get_settings()
    settlement = get_settlement_agent()

    # Get raw body for signature verification
    body = await request.body()

    # Verify webhook HMAC signature
    if not settlement.razorpay.verify_webhook_signature(body, x_razorpay_signature):
        raise HTTPException(status_code=400, detail="Invalid webhook signature")

    # Parse payload
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    event = payload.get("event")
    if not event:
        raise HTTPException(status_code=400, detail="Missing event type")

    # Idempotency check - prevent duplicate processing
    event_id = _extract_razorpay_event_id(payload)
    is_new = await _check_and_mark_idempotency(redis_service, event_id)
    if not is_new:
        # Already processed - return success but don't reprocess
        return WebhookResponse()

    # Process webhook
    action = await settlement.handle_payment_webhook(event, payload)

    # Handle fulfillment if payment succeeded
    if action.get("action") in ("fulfill", "fulfill_recurring"):
        notes = action.get("notes", {})
        session_id = notes.get("session_id")

        if session_id:
            session = await redis_service.get_session(session_id)
            if session:
                # Transition to FULFILLING before triggering fulfillment
                if session.state != SessionState.FULFILLING:
                    session.transition_to(SessionState.FULFILLING)

                # Trigger fulfillment
                fulfillment_result = await settlement.trigger_fulfillment(session, action)

                # Update session with webhook action for orchestrator
                session.metadata["webhook_action"] = action
                await redis_service.save_session(session)

    # Handle failed payment
    elif action.get("action") == "retry":
        notes = action.get("notes", {})
        session_id = notes.get("session_id")

        if session_id:
            session = await redis_service.get_session(session_id)
            if session:
                await settlement.handle_failed_payment(session, action)
                await redis_service.save_session(session)

    # Handle refund
    elif action.get("action") == "refund_confirmed":
        notes = action.get("notes", {})
        session_id = notes.get("session_id")

        if session_id:
            session = await redis_service.get_session(session_id)
            if session:
                session.add_message("system", f"Refund processed: ₹{action.get('amount', 0) / 100:.2f}")
                await redis_service.save_session(session)

    return WebhookResponse()


@router.post("/razorpay/test", response_model=WebhookResponse)
async def razorpay_webhook_test(
    request: Request,
    redis_service=Depends(get_redis_service),
) -> WebhookResponse:
    """
    Test endpoint for webhook development (no signature verification).
    Only available in development mode.
    """
    settings = get_settings()
    if not settings.is_development:
        raise HTTPException(status_code=404, detail="Not found")

    settlement = get_settlement_agent()

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    event = payload.get("event")
    if not event:
        raise HTTPException(status_code=400, detail="Missing event type")

    # Idempotency check for test endpoint too
    event_id = _extract_razorpay_event_id(payload)
    is_new = await _check_and_mark_idempotency(redis_service, event_id)
    if not is_new:
        return WebhookResponse()

    action = await settlement.handle_payment_webhook(event, payload)

    if action.get("action") in ("fulfill", "fulfill_recurring"):
        notes = action.get("notes", {})
        session_id = notes.get("session_id")

        if session_id:
            session = await redis_service.get_session(session_id)
            if session:
                fulfillment_result = await settlement.trigger_fulfillment(session, action)
                session.metadata["webhook_action"] = action
                await redis_service.save_session(session)

    return WebhookResponse()


@router.get("/health")
async def webhook_health() -> dict[str, str]:
    """Webhook endpoint health check."""
    return {"status": "healthy", "endpoint": "razorpay"}