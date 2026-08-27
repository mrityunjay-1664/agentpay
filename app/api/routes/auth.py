"""
Authentication routes for AgentPay.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from uuid import UUID

from app.services.auth import get_auth_service, get_current_user
from app.services.logging import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int


@router.post("/login", response_model=TokenResponse)
async def login(
    request: LoginRequest,
    auth_service=Depends(get_auth_service),
):
    """Login with email and password."""
    # Implementation would be added here
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Login endpoint not yet implemented",
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(
    refresh_token: str,
    auth_service=Depends(get_auth_service),
):
    """Refresh access token using refresh token."""
    # Implementation would be added here
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Refresh token endpoint not yet implemented",
    )


@router.get("/me")
async def get_current_user_info(user=Depends(get_current_user)):
    """Get current user information."""
    return {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "role": getattr(user, "role", "user"),
    }