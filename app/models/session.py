from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_serializer


class SessionState(str, Enum):
    """Possible states of an agent session."""

    INIT = "init"
    SEARCHING = "searching"
    VERIFYING = "verifying"
    NEGOTIATING = "negotiating"
    PAYMENT_PENDING = "payment_pending"
    FULFILLING = "fulfilling"
    COMPLETED = "completed"
    FAILED = "failed"


class NegotiationStep(BaseModel):
    """A single step in the negotiation log."""

    step: int
    action: str  # "coupon_applied", "price_check", "bulk_discount", "counter_offer"
    merchant_id: str
    product_id: str
    original_price: int  # paise
    negotiated_price: int | None = None  # paise
    success: bool
    details: str = ""
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class FulfillmentStatus(BaseModel):
    """Order fulfillment status."""

    order_id: str
    merchant_id: str
    status: Literal["pending", "confirmed", "shipped", "delivered", "cancelled", "failed", "partial_failure"]
    tracking_url: str | None = None
    estimated_delivery: datetime | None = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    raw_response: dict[str, Any] = Field(default_factory=dict)


class CartItem(BaseModel):
    """Item in the shopping cart."""

    product_id: str
    merchant_id: str
    merchant_product_id: str
    name: str
    quantity: int = 1
    unit_price: int  # paise
    total_price: int  # paise
    attributes: dict[str, Any] = Field(default_factory=dict)  # size, color, etc.
    in_stock: bool = True


class Cart(BaseModel):
    """Shopping cart with candidate products and selected items."""

    candidates: list[CartItem] = Field(default_factory=list)  # Products found during search
    selected: list[CartItem] = Field(default_factory=list)  # User-selected items
    subtotal: int = 0  # paise
    discount: int = 0  # paise
    tax: int = 0  # paise
    shipping: int = 0  # paise
    total: int = 0  # paise

    def recalculate(self) -> None:
        """Recalculate totals from selected items."""
        self.subtotal = sum(item.total_price for item in self.selected)
        self.total = self.subtotal - self.discount + self.tax + self.shipping


class AgentSession(BaseModel):
    """Main session state for the conversational agent."""

    session_id: UUID = Field(default_factory=uuid4)
    user_id: str
    state: SessionState = SessionState.INIT
    intent: str = ""  # User's natural language request
    cart: Cart = Field(default_factory=Cart)
    negotiation_log: list[NegotiationStep] = Field(default_factory=list)
    payment_reference: str | None = None
    fulfillment_status: FulfillmentStatus | None = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)

    # Conversation history for context
    conversation_history: list[dict[str, Any]] = Field(default_factory=list)

    @field_serializer("session_id")
    def serialize_uuid(self, value: UUID) -> str:
        return str(value)

    def add_message(self, role: str, content: str, metadata: dict | None = None) -> None:
        """Add a message to conversation history."""
        self.conversation_history.append(
            {
                "role": role,
                "content": content,
                "timestamp": datetime.now().isoformat(),
                "metadata": metadata or {},
            }
        )
        self.updated_at = datetime.now(timezone.utc)

    def transition_to(self, new_state: SessionState) -> None:
        """Transition to a new state with validation."""
        valid_transitions = {
            SessionState.INIT: {SessionState.SEARCHING, SessionState.FAILED},
            SessionState.SEARCHING: {SessionState.VERIFYING, SessionState.FAILED},
            SessionState.VERIFYING: {SessionState.NEGOTIATING, SessionState.FAILED},
            SessionState.NEGOTIATING: {SessionState.PAYMENT_PENDING, SessionState.FAILED},
            SessionState.PAYMENT_PENDING: {SessionState.FULFILLING, SessionState.FAILED},
            SessionState.FULFILLING: {SessionState.COMPLETED, SessionState.FAILED},
            SessionState.COMPLETED: set(),
            SessionState.FAILED: {SessionState.INIT},  # Allow retry
        }

        if new_state not in valid_transitions.get(self.state, set()):
            raise ValueError(f"Invalid state transition: {self.state} -> {new_state}")

        self.state = new_state
        self.updated_at = datetime.now(timezone.utc)