"""Settlement agent for payment processing and order fulfillment."""

import hashlib
import hmac
import time
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import razorpay
from pydantic import BaseModel

from app.config import get_settings
from app.models.payment import (
    CustomerDetails,
    MandateFrequency,
    NotifyConfig,
    PaymentLink,
    PaymentLinkRequest,
    PaymentMethod,
    PaymentSession,
    PaymentStatus,
    UPIMandate,
    UPIMandateRequest,
)
from app.models.session import AgentSession, Cart, CartItem, SessionState, FulfillmentStatus
from app.agents.merchant_agent import get_merchant_agent


class RazorpayService:
    """Service for Razorpay payment operations."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client: razorpay.Client | None = None

    @property
    def client(self) -> razorpay.Client:
        """Get or create Razorpay client."""
        if self._client is None:
            self._client = razorpay.Client(
                auth=(self._settings.razorpay_key_id, self._settings.razorpay_key_secret)
            )
        return self._client

    def _generate_idempotency_key(self, session_id: UUID, attempt: int = 1) -> str:
        """Generate idempotency key for payment link creation."""
        data = f"{session_id}:{attempt}:{int(time.time() * 1000)}"
        return hashlib.sha256(data.encode()).hexdigest()[:32]

    async def create_payment_link(
        self,
        session: AgentSession,
        customer: CustomerDetails,
        amount: int | None = None,
        currency: str = "INR",
        description: str | None = None,
        expire_minutes: int = 15,
        notify: NotifyConfig | None = None,
        upi_link: bool = True,
        notes: dict[str, str] | None = None,
    ) -> tuple[PaymentLink, PaymentSession]:
        """
        Create a Razorpay payment link for the session.
        Returns (PaymentLink, PaymentSession).
        """
        # Calculate amount from cart if not provided
        if amount is None:
            session.cart.recalculate()
            amount = session.cart.total

        # Generate idempotency key
        idempotency_key = self._generate_idempotency_key(session.session_id)

        # Prepare request
        request = PaymentLinkRequest(
            amount=amount,
            currency=currency,
            customer=customer,
            notify=notify or NotifyConfig(),
            upi_link=upi_link,
            expire_by=int(time.time()) + (expire_minutes * 60),
            notes={
                "session_id": str(session.session_id),
                "user_id": session.user_id,
                "intent": session.intent,
                **(notes or {}),
            },
        )

        # Create payment link via Razorpay
        try:
            response = self.client.payment_link.create(
                {
                    "amount": request.amount,
                    "currency": request.currency,
                    "customer": {
                        "name": request.customer.name,
                        "email": request.customer.email,
                        "contact": request.customer.phone,
                    },
                    "notify": {
                        "sms": request.notify.sms,
                        "email": request.notify.email,
                        "whatsapp": request.notify.whatsapp,
                    },
                    "upi_link": request.upi_link,
                    "expire_by": request.expire_by,
                    "notes": request.notes,
                    "callback_url": request.callback_url,
                    "callback_method": request.callback_method,
                }
            )
        except Exception as e:
            raise RuntimeError(f"Failed to create payment link: {e}") from e

        # Parse response
        payment_link = PaymentLink(
            id=response["id"],
            entity=response["entity"],
            amount=response["amount"],
            amount_paid=response["amount_paid"],
            currency=response["currency"],
            status=PaymentStatus(response["status"]),
            reference_id=response.get("reference_id"),
            description=response.get("description"),
            customer=CustomerDetails(**response["customer"]),
            notify=NotifyConfig(**response["notify"]),
            upi_link=response["upi_link"],
            short_url=response["short_url"],
            expires_at=response.get("expire_by"),
            created_at=response["created_at"],
            updated_at=response.get("updated_at"),
        )

        # Create payment session record
        payment_session = PaymentSession(
            session_id=session.session_id,
            payment_link_id=payment_link.id,
            amount=amount,
            currency=currency,
            method=PaymentMethod.UPI,
            status=PaymentStatus.CREATED,
            idempotency_key=idempotency_key,
            metadata={
                "cart_items": [
                    {
                        "product_id": item.product_id,
                        "merchant_id": item.merchant_id,
                        "name": item.name,
                        "quantity": item.quantity,
                        "unit_price": item.unit_price,
                    }
                    for item in session.cart.selected
                ],
            },
        )

        # Update agent session
        session.payment_reference = payment_link.id
        # State transition is handled by caller (payment_node)

        return payment_link, payment_session

    async def create_upi_mandate(
        self,
        session: AgentSession,
        customer: CustomerDetails,
        amount: int,
        frequency: MandateFrequency = MandateFrequency.MONTHLY,
        max_amount: int | None = None,
        start_at: int | None = None,
        expire_at: int | None = None,
        notes: dict[str, str] | None = None,
    ) -> tuple[UPIMandate, PaymentSession]:
        """
        Create a UPI mandate for recurring payments.
        Returns (UPIMandate, PaymentSession).
        """
        request = UPIMandateRequest(
            amount=amount,
            frequency=frequency,
            customer=customer,
            max_amount=max_amount,
            start_at=start_at or int(time.time()),
            expire_at=expire_at,
            notes={
                "session_id": str(session.session_id),
                "user_id": session.user_id,
                **(notes or {}),
            },
        )

        try:
            response = self.client.mandate.create(
                {
                    "amount": request.amount,
                    "currency": request.currency,
                    "frequency": request.frequency.value,
                    "customer": {
                        "name": request.customer.name,
                        "email": request.customer.email,
                        "contact": request.customer.phone,
                    },
                    "max_amount": request.max_amount,
                    "start_at": request.start_at,
                    "expire_at": request.expire_at,
                    "notes": request.notes,
                }
            )
        except Exception as e:
            raise RuntimeError(f"Failed to create UPI mandate: {e}") from e

        mandate = UPIMandate(
            id=response["id"],
            entity=response["entity"],
            amount=response["amount"],
            currency=response["currency"],
            frequency=MandateFrequency(response["frequency"]),
            status=response["status"],
            customer=CustomerDetails(**response["customer"]),
            next_debit_at=response.get("next_debit_at"),
            created_at=response["created_at"],
            updated_at=response.get("updated_at"),
        )

        payment_session = PaymentSession(
            session_id=session.session_id,
            mandate_id=mandate.id,
            amount=amount,
            currency="INR",
            method=PaymentMethod.UPI_MANDATE,
            status=PaymentStatus.CREATED,
            idempotency_key=self._generate_idempotency_key(session.session_id),
            metadata={"mandate_frequency": frequency.value},
        )

        session.payment_reference = mandate.id
        session.transition_to(type(session.state).PAYMENT_PENDING)

        return mandate, payment_session

    def verify_webhook_signature(self, payload: bytes, signature: str) -> bool:
        """Verify Razorpay webhook signature."""
        expected_signature = hmac.new(
            self._settings.razorpay_webhook_secret.encode(),
            payload,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected_signature, signature)

    async def get_payment(self, payment_id: str) -> dict[str, Any]:
        """Fetch payment details from Razorpay."""
        return self.client.payment.fetch(payment_id)

    async def get_payment_link(self, link_id: str) -> dict[str, Any]:
        """Fetch payment link details from Razorpay."""
        return self.client.payment_link.fetch(link_id)

    async def get_mandate(self, mandate_id: str) -> dict[str, Any]:
        """Fetch mandate details from Razorpay."""
        return self.client.mandate.fetch(mandate_id)


class SettlementAgent:
    """Agent responsible for payment processing and order fulfillment."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._razorpay = RazorpayService()

    @property
    def razorpay(self) -> RazorpayService:
        return self._razorpay

    async def process_checkout(
        self,
        session: AgentSession,
        customer: CustomerDetails,
        payment_method: PaymentMethod = PaymentMethod.UPI,
        expire_minutes: int = 15,
    ) -> tuple[PaymentLink | UPIMandate, PaymentSession]:
        """
        Process checkout for a session.
        Returns payment link or mandate and payment session.
        """
        if payment_method == PaymentMethod.UPI_MANDATE:
            # For mandates, use first item amount as recurring amount
            session.cart.recalculate()
            amount = session.cart.selected[0].unit_price if session.cart.selected else session.cart.total
            return await self._razorpay.create_upi_mandate(
                session=session,
                customer=customer,
                amount=amount,
            )
        else:
            return await self._razorpay.create_payment_link(
                session=session,
                customer=customer,
                expire_minutes=expire_minutes,
            )

    async def handle_payment_webhook(
        self,
        event: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Handle payment webhook from Razorpay.
        Returns action to take (fulfillment info).
        """
        # Razorpay webhooks nest the entity under payload.payload.{type}.entity
        payload_entity = payload.get("payload", {})

        if event == "payment.captured":
            payment_data = payload_entity.get("payment", {}).get("entity", {})
            return {
                "action": "fulfill",
                "payment_id": payment_data.get("id"),
                "order_id": payment_data.get("order_id"),
                "amount": payment_data.get("amount"),
                "currency": payment_data.get("currency"),
                "method": payment_data.get("method"),
                "status": "paid",
                "notes": payment_data.get("notes", {}),
            }

        elif event == "payment.failed":
            payment_data = payload_entity.get("payment", {}).get("entity", {})
            return {
                "action": "retry",
                "payment_id": payment_data.get("id"),
                "error_code": payment_data.get("error_code"),
                "error_description": payment_data.get("error_description"),
                "notes": payment_data.get("notes", {}),
            }

        elif event == "payment_link.paid":
            link_data = payload_entity.get("payment_link", {}).get("entity", {})
            return {
                "action": "fulfill",
                "payment_link_id": link_data.get("id"),
                "amount": link_data.get("amount"),
                "currency": link_data.get("currency"),
                "notes": link_data.get("notes", {}),
            }

        elif event == "mandate.executed":
            mandate_data = payload_entity.get("mandate", {}).get("entity", {})
            return {
                "action": "fulfill_recurring",
                "mandate_id": mandate_data.get("id"),
                "amount": mandate_data.get("amount"),
                "currency": mandate_data.get("currency"),
                "notes": mandate_data.get("notes", {}),
            }

        elif event == "refund.processed":
            refund_data = payload_entity.get("refund", {}).get("entity", {})
            return {
                "action": "refund_confirmed",
                "refund_id": refund_data.get("id"),
                "payment_id": refund_data.get("payment_id"),
                "amount": refund_data.get("amount"),
            }

        return {"action": "ignore", "event": event}

    async def trigger_fulfillment(
        self,
        session: AgentSession,
        payment_action: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Trigger order fulfillment with merchant(s).
        Calls the merchant API agent to place actual orders.
        State transition to FULFILLING is handled by caller.
        """
        merchant_agent = get_merchant_agent()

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
            "name": session.metadata.get("customer", {}).get("name"),
            "address": session.metadata.get("customer", {}).get("address"),
            "city": session.metadata.get("customer", {}).get("city"),
            "state": session.metadata.get("customer", {}).get("state"),
            "postal_code": session.metadata.get("customer", {}).get("postal_code"),
            "phone": session.metadata.get("customer", {}).get("phone"),
            "email": session.metadata.get("customer", {}).get("email"),
        }

        payment_reference = session.payment_reference or payment_action.get("payment_id", "")

        # Group by merchant and place orders
        fulfillment_result = {
            "order_id": f"ORD-{uuid4().hex[:12].upper()}",
            "status": "confirmed",
            "merchant_orders": [],
        }

        # Group items by merchant
        items_by_merchant: dict[str, list[dict]] = {}
        for item in cart_items:
            mid = item["merchant_id"]
            if mid not in items_by_merchant:
                items_by_merchant[mid] = []
            items_by_merchant[mid].append(item)

        # Place order with each merchant
        for merchant_id, items in items_by_merchant.items():
            adapter = merchant_agent.get_adapter(merchant_id)
            if adapter:
                try:
                    order_result = await adapter.place_order(items, shipping_address, payment_reference)
                    fulfillment_result["merchant_orders"].append({
                        "merchant_id": merchant_id,
                        "order_result": order_result,
                        "status": "confirmed",
                        "items": items,
                    })
                except Exception as e:
                    fulfillment_result["merchant_orders"].append({
                        "merchant_id": merchant_id,
                        "status": "failed",
                        "error": str(e),
                        "items": items,
                    })

        # Determine overall status
        all_confirmed = all(mo["status"] == "confirmed" for mo in fulfillment_result["merchant_orders"])
        any_failed = any(mo["status"] == "failed" for mo in fulfillment_result["merchant_orders"])

        if all_confirmed:
            fulfillment_result["status"] = "confirmed"
            new_state = SessionState.COMPLETED
        elif any_failed:
            fulfillment_result["status"] = "partial_failure"
            new_state = SessionState.FAILED
        else:
            fulfillment_result["status"] = "pending"
            new_state = SessionState.FULFILLING

        # Update session fulfillment status
        first_merchant = session.cart.selected[0].merchant_id if session.cart.selected else ""
        session.fulfillment_status = FulfillmentStatus(
            order_id=fulfillment_result["order_id"],
            merchant_id=first_merchant,
            status=fulfillment_result["status"],
        )

        # Only transition if not already in a terminal state
        current_state = session.state
        if current_state not in (SessionState.COMPLETED, SessionState.FAILED):
            session.transition_to(new_state)

        return fulfillment_result

    async def handle_failed_payment(
        self,
        session: AgentSession,
        error_info: dict[str, Any],
    ) -> dict[str, Any]:
        """Handle failed payment - notify user, offer retry."""
        session.transition_to(type(session.state).FAILED)

        return {
            "action": "notify_user",
            "message": f"Payment failed: {error_info.get('error_description', 'Unknown error')}",
            "retry_available": True,
            "error_code": error_info.get("error_code"),
        }


# Global agent instance
_settlement_agent: SettlementAgent | None = None


def get_settlement_agent() -> SettlementAgent:
    """Get or create the global settlement agent instance."""
    global _settlement_agent
    if _settlement_agent is None:
        _settlement_agent = SettlementAgent()
    return _settlement_agent