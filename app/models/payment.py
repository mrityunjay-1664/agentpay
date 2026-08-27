"""Payment and webhook models."""

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_serializer


class PaymentMethod(str, Enum):
    """Payment method types."""

    UPI = "upi"
    CARD = "card"
    NETBANKING = "netbanking"
    WALLET = "wallet"
    EMI = "emi"
    UPI_MANDATE = "upi_mandate"


class PaymentStatus(str, Enum):
    """Payment status."""

    CREATED = "created"
    ATTEMPTED = "attempted"
    PAID = "paid"
    FAILED = "failed"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"
    PARTIALLY_REFUNDED = "partially_refunded"


class MandateFrequency(str, Enum):
    """UPI Mandate frequency."""

    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"
    QUARTERLY = "QUARTERLY"
    YEARLY = "YEARLY"


class CustomerDetails(BaseModel):
    """Customer details for payment."""

    name: str
    email: str
    phone: str
    address: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str = "India"


class NotifyConfig(BaseModel):
    """Notification configuration for payment link."""

    sms: bool = True
    email: bool = True
    whatsapp: bool = False


class PaymentLinkRequest(BaseModel):
    """Request to create a payment link."""

    amount: int  # paise
    currency: str = "INR"
    customer: CustomerDetails
    notify: NotifyConfig = Field(default_factory=NotifyConfig)
    upi_link: bool = True
    expire_by: int | None = None  # Unix timestamp
    notes: dict[str, str] = Field(default_factory=dict)
    callback_url: str | None = None
    callback_method: str = "get"


class PaymentLink(BaseModel):
    """Razorpay payment link response."""

    id: str
    entity: str = "payment_link"
    amount: int
    amount_paid: int
    currency: str
    status: PaymentStatus
    reference_id: str | None = None
    description: str | None = None
    customer: CustomerDetails
    notify: NotifyConfig
    upi_link: bool
    short_url: str
    expires_at: int | None = None
    created_at: int
    updated_at: int | None = None


class UPIMandateRequest(BaseModel):
    """Request to create a UPI mandate."""

    amount: int  # paise
    currency: str = "INR"
    frequency: MandateFrequency
    customer: CustomerDetails
    max_amount: int | None = None  # Maximum amount per debit
    start_at: int | None = None  # Unix timestamp
    expire_at: int | None = None  # Unix timestamp
    notes: dict[str, str] = Field(default_factory=dict)


class UPIMandate(BaseModel):
    """UPI Mandate response."""

    id: str
    entity: str = "mandate"
    amount: int
    currency: str
    frequency: MandateFrequency
    status: str
    customer: CustomerDetails
    next_debit_at: int | None = None
    created_at: int
    updated_at: int | None = None


class PaymentSession(BaseModel):
    """Payment session linked to agent session."""

    id: UUID = Field(default_factory=uuid4)
    session_id: UUID  # AgentSession ID
    payment_link_id: str | None = None
    mandate_id: str | None = None
    amount: int  # paise
    currency: str = "INR"
    method: PaymentMethod = PaymentMethod.UPI
    status: PaymentStatus = PaymentStatus.CREATED
    idempotency_key: str
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_serializer("id", "session_id")
    def serialize_uuid(self, value: UUID) -> str:
        return str(value)


# Webhook Models
class WebhookEvent(BaseModel):
    """Base webhook event."""

    event: str
    account_id: str
    created_at: int


class PaymentWebhookPayload(BaseModel):
    """Payment captured webhook payload."""

    event: str = "payment.captured"
    payload: dict[str, Any]


class PaymentEntity(BaseModel):
    """Payment entity from webhook."""

    id: str
    entity: str = "payment"
    amount: int
    currency: str
    status: PaymentStatus
    method: PaymentMethod
    order_id: str | None = None
    invoice_id: str | None = None
    international: bool = False
    wallet: str | None = None
    vpa: str | None = None
    email: str
    contact: str
    notes: dict[str, str] = Field(default_factory=dict)
    fee: int | None = None
    tax: int | None = None
    error_code: str | None = None
    error_description: str | None = None
    created_at: int


class MandateWebhookPayload(BaseModel):
    """Mandate executed webhook payload."""

    event: str = "mandate.executed"
    payload: dict[str, Any]


class MandateEntity(BaseModel):
    """Mandate entity from webhook."""

    id: str
    entity: str = "mandate"
    amount: int
    currency: str
    frequency: MandateFrequency
    status: str
    next_debit_at: int | None = None
    created_at: int


class RefundWebhookPayload(BaseModel):
    """Refund processed webhook payload."""

    event: str = "refund.processed"
    payload: dict[str, Any]


class RefundEntity(BaseModel):
    """Refund entity from webhook."""

    id: str
    entity: str = "refund"
    amount: int
    currency: str
    payment_id: str
    status: str
    speed_processed: str | None = None
    created_at: int


# Union type for all webhook payloads
WebhookPayload = (
    PaymentWebhookPayload
    | MandateWebhookPayload
    | RefundWebhookPayload
)