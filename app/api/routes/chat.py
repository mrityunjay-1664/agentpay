"""Chat API routes for conversational commerce."""

import uuid
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.config import get_settings
from app.models.session import AgentSession, SessionState
from app.agents.orchestrator import get_orchestrator, AgentState
from app.services.redis_service import get_redis_service


router = APIRouter(prefix="/chat", tags=["chat"])


class ChatRequest(BaseModel):
    """Incoming chat message."""

    message: str = Field(..., min_length=1, max_length=2000)
    session_id: str | None = None
    user_id: str = "anonymous"
    metadata: dict[str, Any] = Field(default_factory=dict)


class ChatResponse(BaseModel):
    """Chat response."""

    session_id: str
    message: str
    state: SessionState
    data: dict[str, Any] = Field(default_factory=dict)
    requires_action: bool = False
    action_type: str | None = None
    action_data: dict[str, Any] | None = None


class SessionCreateRequest(BaseModel):
    """Request to create a new session."""

    user_id: str = "anonymous"
    intent: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class SessionCreateResponse(BaseModel):
    """Session creation response."""

    session_id: str
    state: SessionState


async def get_or_create_session(
    request: ChatRequest,
    redis_service=Depends(get_redis_service),
) -> AgentSession:
    """Get existing session or create new one."""
    if request.session_id:
        session = await redis_service.get_session(request.session_id)
        if session:
            return session

    # Create new session
    session = AgentSession(
        user_id=request.user_id,
        intent=request.message,
        metadata=request.metadata,
    )
    session.add_message("user", request.message)
    await redis_service.save_session(session)
    return session


@router.post("", response_model=ChatResponse)
async def chat_endpoint(
    request: ChatRequest,
    session: AgentSession = Depends(get_or_create_session),
) -> ChatResponse:
    """
    Process a chat message through the agent orchestrator.
    """
    orchestrator = get_orchestrator()
    redis_service = get_redis_service()

    # Update session with new message
    session.intent = request.message
    session.add_message("user", request.message)

    # Prepare initial state
    initial_state: AgentState = {
        "session": session,
        "current_step": "init",
        "user_message": request.message,
        "agent_outputs": {},
        "error": None,
    }

    # Run orchestrator
    config = {"configurable": {"thread_id": str(session.session_id)}}

    try:
        # Stream execution for real-time updates
        final_state = None
        async for chunk in orchestrator.astream(initial_state, config=config):
            # chunk contains the state after each node
            for node_name, node_state in chunk.items():
                if isinstance(node_state, dict):
                    final_state = node_state

        if final_state:
            session = final_state["session"]
            await redis_service.save_session(session)

            # Build response
            last_message = session.conversation_history[-1] if session.conversation_history else {}
            response_data = final_state.get("agent_outputs", {})

            # Check if payment action is needed
            requires_action = False
            action_type = None
            action_data = None

            if "payment" in response_data:
                payment_info = response_data["payment"]
                if payment_info.get("payment_url"):
                    requires_action = True
                    action_type = "payment"
                    action_data = {
                        "payment_url": payment_info["payment_url"],
                        "amount": payment_info["amount"],
                        "expires_at": payment_info.get("expires_at"),
                    }

            return ChatResponse(
                session_id=str(session.session_id),
                message=last_message.get("content", ""),
                state=session.state,
                data=response_data,
                requires_action=requires_action,
                action_type=action_type,
                action_data=action_data,
            )
        else:
            return ChatResponse(
                session_id=str(session.session_id),
                message="I'm processing your request...",
                state=session.state,
                data={},
            )

    except Exception as e:
        session.transition_to(SessionState.FAILED)
        session.add_message("assistant", f"Error: {str(e)}")
        await redis_service.save_session(session)

        raise HTTPException(status_code=500, detail=str(e))


@router.post("/session", response_model=SessionCreateResponse)
async def create_session(
    request: SessionCreateRequest,
    redis_service=Depends(get_redis_service),
) -> SessionCreateResponse:
    """Create a new chat session."""
    session = AgentSession(
        user_id=request.user_id,
        intent=request.intent,
        metadata=request.metadata,
    )
    await redis_service.save_session(session)

    return SessionCreateResponse(
        session_id=str(session.session_id),
        state=session.state,
    )


@router.get("/session/{session_id}")
async def get_session(
    session_id: str,
    redis_service=Depends(get_redis_service),
) -> AgentSession:
    """Get session by ID."""
    session = await redis_service.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@router.delete("/session/{session_id}")
async def delete_session(
    session_id: str,
    redis_service=Depends(get_redis_service),
) -> dict[str, str]:
    """Delete a session."""
    deleted = await redis_service.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "deleted"}


@router.post("/session/{session_id}/select")
async def select_products(
    session_id: str,
    product_ids: list[str],
    redis_service=Depends(get_redis_service),
) -> ChatResponse:
    """Select products from candidates for purchase."""
    session = await redis_service.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    # Move selected products from candidates to selected
    selected_items = []
    for pid in product_ids:
        for candidate in session.cart.candidates:
            if candidate.product_id == pid:
                selected_items.append(candidate)
                break

    session.cart.selected = selected_items
    session.cart.recalculate()
    session.add_message("user", f"Selected {len(selected_items)} items")

    # Save and continue to payment
    await redis_service.save_session(session)

    orchestrator = get_orchestrator()
    config = {"configurable": {"thread_id": str(session.session_id)}}

    initial_state: AgentState = {
        "session": session,
        "current_step": "negotiate",
        "user_message": "Proceed to payment",
        "agent_outputs": {},
        "error": None,
    }

    final_state = None
    async for chunk in orchestrator.astream(initial_state, config=config):
        for node_name, node_state in chunk.items():
            if isinstance(node_state, dict):
                final_state = node_state

    if final_state:
        session = final_state["session"]
        await redis_service.save_session(session)

        last_message = session.conversation_history[-1] if session.conversation_history else {}
        response_data = final_state.get("agent_outputs", {})

        requires_action = False
        action_type = None
        action_data = None

        if "payment" in response_data:
            payment_info = response_data["payment"]
            if payment_info.get("payment_url"):
                requires_action = True
                action_type = "payment"
                action_data = {
                    "payment_url": payment_info["payment_url"],
                    "amount": payment_info["amount"],
                    "expires_at": payment_info.get("expires_at"),
                }

        return ChatResponse(
            session_id=str(session.session_id),
            message=last_message.get("content", ""),
            state=session.state,
            data=response_data,
            requires_action=requires_action,
            action_type=action_type,
            action_data=action_data,
        )

    return ChatResponse(
        session_id=str(session.session_id),
        message="Processing selection...",
        state=session.state,
        data={},
    )


@router.get("/session/{session_id}/candidates")
async def get_candidates(
    session_id: str,
    redis_service=Depends(get_redis_service),
) -> dict[str, Any]:
    """Get product candidates for a session."""
    session = await redis_service.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    return {
        "candidates": [
            {
                "product_id": c.product_id,
                "merchant_id": c.merchant_id,
                "name": c.name,
                "price": c.unit_price / 100,
                "quantity": c.quantity,
                "in_stock": c.in_stock,
                "attributes": c.attributes,
            }
            for c in session.cart.candidates
        ],
        "selected": [
            {
                "product_id": c.product_id,
                "merchant_id": c.merchant_id,
                "name": c.name,
                "price": c.unit_price / 100,
                "quantity": c.quantity,
            }
            for c in session.cart.selected
        ],
        "cart_total": session.cart.total / 100,
    }