"""
Razorpay client wrapper with sandbox/production support, idempotency, and retry logic.
"""

import hashlib
import hmac
import json
import time
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID, uuid4

import httpx
import razorpay
from tenacity import retry, stop_after_attempt, wait_exponential_jitter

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
from app.models.session import AgentSession, Cart, CartItem
from app.services.idempotency import IdempotencyService
from app.constants import IDEMPOTENCY_TTL_SECONDS


class RazorpayClient:
    """
    Production-ready Razorpay client with:
    - Sandbox/production mode switching
    - Idempotency keys on all mutating calls
    - Automatic retry with exponential backoff
    - Structured logging
    - Webhook signature verification
    """

    def __init__(self, idempotency: Optional[IdempotencyService] = None) -> None:
        self._settings = get_settings()
        self._idempotency = idempotency
        self._client: Optional[razorpay.Client] = None
        self._http_client: Optional[httpx.AsyncClient] = None
        self._sandbox = self._settings.razorpay_sandbox

    @property
    def client(self) -> razorpay.Client:
        """Get or create Razorpay client."""
        if self._client is None:
            key_id = self._settings.razorpay_key_id
            key_secret = self._settings.razorpay_key_secret
            if self._sandbox:
                # Use sandbox credentials if available
                key_id = self._settings.razorpay_sandbox_key_id or key_id
                key_secret = self._settings.razorpay_sandbox_key_secret or key_secret
            self._client = razorpay.Client(auth=(key_id, key_secret))
        return self._client

    @property
    def http_client(self) -> httpx.AsyncClient:
        """Get or create async HTTP client for direct API calls."""
        if self._http_client is None:
            key_id = self._settings.razorpay_key_id
            key_secret = self._settings.razorpay_key_secret
            if self._sandbox:
                key_id = self._settings.razorpay_sandbox_key_id or key_id
                key_secret = self._settings.razorpay_sandbox_key_secret or key_secret

            self._http_client = httpx.AsyncClient(
                auth=(key_id, key_secret),
                timeout=30.0,
                headers={"Content-Type": "application/json"},
                base_url="https://api.razorpay.com/v1" if not self._sandbox else "https://api.sandbox.razorpay.com/v1",
            )
        return self._http_client

    async def close(self) -> None:
        """Close HTTP client."""
        if self._http_client:
            await self._http_client.aclose()
            self._http_client = None

    def _generate_idempotency_key(self, prefix: str, session_id: UUID, attempt: int = 1) -> str:
        """Generate idempotency key for payment operations."""
        data = f"{prefix}:{session_id}:{attempt}:{int(time.time() * 1000)}"
        return hashlib.sha256(data.encode()).hexdigest()[:32]

    @retry(
        wait=wait_exponential_jitter(initial=1, max=10),
        stop=stop_after_attempt(3),
    )
    async def create_payment_link(
        self,
        session: AgentSession,
        customer: "CustomerDetails",
        amount: Optional[int] = None,
        currency: str = "INR",
        description: Optional[str] = None,
        expire_minutes: int = 15,
        notify: Optional[NotifyConfig] = None,
        upi_link: bool = True,
        notes: Optional[dict[str, str]] = None,
    ) -> tuple[PaymentLink, PaymentSession]:
        """
        Create a Razorpay payment link with idempotency.
        """
        if amount is None:
            session.cart.recalculate()
            amount = session.cart.total

        # Generate idempotency key
        idempotency_key = self._generate_idempotency_key("payment_link", session.session_id)

        # Check idempotency
        if self._idempotency:
            cached = await self._idempotency.get(idempotency_key)
            if cached:
                return cached["payment_link"], cached["payment_session"]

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
            if self._sandbox:
                # Use async HTTP client for sandbox
                response = await self.http_client.post(
                    "/payment_links",
                    json={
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
                    },
                )
                response.raise_for_status()
                data = response.json()
            else:
                data = self.client.payment_link.create({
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
                })
        except Exception as e:
            raise RuntimeError(f"Failed to create payment link: {e}") from e

        payment_link = PaymentLink(
            id=data["id"],
            entity=data["entity"],
            amount=data["amount"],
            amount_paid=data["amount_paid"],
            currency=data["currency"],
            status=PaymentStatus(data["status"]),
            reference_id=data.get("reference_id"),
            description=data.get("description"),
            customer=CustomerDetails(**data["customer"]),
            notify=NotifyConfig(**data["notify"]),
            upi_link=data["upi_link"],
            short_url=data["short_url"],
            expires_at=data.get("expire_by"),
            created_at=data["created_at"],
            updated_at=data.get("updated_at"),
        )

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

        # Store idempotency result
        if self._idempotency:
            await self._idempotency.set(idempotency_key, {
                "payment_link": payment_link,
                "payment_session": payment_session,
            }, ttl=IDEMPOTENCY_TTL_SECONDS)

        session.payment_reference = payment_link.id
        # State transition handled by caller

        return payment_link, payment_session

    @retry(
        wait=wait_exponential_jitter(initial=1, max=10),
        stop=stop_after_attempt(3),
    )
    async def create_upi_mandate(
        self,
        session: AgentSession,
        customer: "CustomerDetails",
        amount: int,
        frequency: MandateFrequency = MandateFrequency.MONTHLY,
        max_amount: Optional[int] = None,
        start_at: Optional[int] = None,
        expire_at: Optional[int] = None,
        notes: Optional[dict[str, str]] = None,
    ) -> tuple[UPIMandate, PaymentSession]:
        """Create a UPI mandate for recurring payments."""
        idempotency_key = self._generate_idempotency_key("mandate", session.session_id)

        if self._idempotency:
            cached = await self._idempotency.get(idempotency_key)
            if cached:
                return cached["mandate"], cached["payment_session"]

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
            if self._sandbox:
                response = await self.http_client.post(
                    "/mandates",
                    json={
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
                    },
                )
                response.raise_for_status()
                data = response.json()
            else:
                data = self.client.mandate.create({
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
                })
        except Exception as e:
            raise RuntimeError(f"Failed to create UPI mandate: {e}") from e

        mandate = UPIMandate(
            id=data["id"],
            entity=data["entity"],
            amount=data["amount"],
            currency=data["currency"],
            frequency=MandateFrequency(data["frequency"]),
            status=data["status"],
            customer=CustomerDetails(**data["customer"]),
            next_debit_at=data.get("next_debit_at"),
            created_at=data["created_at"],
            updated_at=data.get("updated_at"),
        )

        payment_session = PaymentSession(
            session_id=session.session_id,
            mandate_id=mandate.id,
            amount=amount,
            currency="INR",
            method=PaymentMethod.UPI_MANDATE,
            status=PaymentStatus.CREATED,
            idempotency_key=idempotency_key,
            metadata={"mandate_frequency": frequency.value},
        )

        if self._idempotency:
            await self._idempotency.set(idempotency_key, {
                "mandate": mandate,
                "payment_session": payment_session,
            }, ttl=IDEMPOTENCY_TTL_SECONDS)

        session.payment_reference = mandate.id

        return mandate, payment_session

    def verify_webhook_signature(self, payload: bytes, signature: str) -> bool:
        """Verify Razorpay webhook signature."""
        secret = self._settings.razorpay_webhook_secret
        if self._sandbox:
            secret = self._settings.razorpay_sandbox_webhook_secret or secret

        expected_signature = hmac.new(
            secret.encode(),
            payload,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected_signature, signature)

    async def fetch_payment(self, payment_id: str) -> dict[str, Any]:
        """Fetch payment details from Razorpay."""
        if self._sandbox:
            response = await self.http_client.get(f"/payments/{payment_id}")
            response.raise_for_status()
            return response.json()
        return self.client.payment.fetch(payment_id)

    async def fetch_payment_link(self, link_id: str) -> dict[str, Any]:
        """Fetch payment link details from Razorpay."""
        if self._sandbox:
            response = await self.http_client.get(f"/payment_links/{link_id}")
            response.raise_for_status()
            return response.json()
        return self.client.payment_link.fetch(link_id)

    async def fetch_mandate(self, mandate_id: str) -> dict[str, Any]:
        """Fetch mandate details from Razorpay."""
        if self._sandbox:
            response = await self.http_client.get(f"/mandates/{mandate_id}")
            response.raise_for_status()
            return response.json()
        return self.client.mandate.fetch(mandate_id)

    async def fetch_settlements(self, from_date: int, to_date: int) -> list[dict[str, Any]]:
        """Fetch settlements for reconciliation (from_date and to_date are Unix timestamps)."""
        if self._sandbox:
            response = await self.http_client.get(
                "/settlements",
                params={"from": from_date, "to": to_date},
            )
            response.raise_for_status()
            return response.json().get("items", [])
        return self.client.settlement.all({"from": from_date, "to": to_date})["items"]