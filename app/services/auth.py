"""
Authentication and authorization service for AgentPay.
Implements OAuth2/JWT with refresh tokens, RBAC, and secure password hashing.
"""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Set
from uuid import UUID

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db_session
from app.models.database import User
from app.services.logging import get_logger, log_payment_event

logger = get_logger("agentpay.auth")


class TokenType(str):
    ACCESS = "access"
    REFRESH = "refresh"


class Permission(str):
    """System permissions."""
    # Session permissions
    SESSION_CREATE = "session:create"
    SESSION_READ = "session:read"
    SESSION_UPDATE = "session:update"
    SESSION_DELETE = "session:delete"

    # Payment permissions
    PAYMENT_CREATE = "payment:create"
    PAYMENT_READ = "payment:read"
    PAYMENT_REFUND = "payment:refund"

    # Order permissions
    ORDER_CREATE = "order:create"
    ORDER_READ = "order:read"
    ORDER_CANCEL = "order:cancel"

    # Admin permissions
    ADMIN_USERS_READ = "admin:users:read"
    ADMIN_USERS_WRITE = "admin:users:write"
    ADMIN_RECONCILIATION = "admin:reconciliation"
    ADMIN_AUDIT_READ = "admin:audit:read"


# Role to permissions mapping
ROLE_PERMISSIONS: dict[str, Set[str]] = {
    "user": {
        Permission.SESSION_CREATE,
        Permission.SESSION_READ,
        Permission.SESSION_UPDATE,
        Permission.PAYMENT_CREATE,
        Permission.PAYMENT_READ,
        Permission.ORDER_CREATE,
        Permission.ORDER_READ,
        Permission.ORDER_CANCEL,
    },
    "admin": {
        Permission.SESSION_CREATE,
        Permission.SESSION_READ,
        Permission.SESSION_UPDATE,
        Permission.SESSION_DELETE,
        Permission.PAYMENT_CREATE,
        Permission.PAYMENT_READ,
        Permission.PAYMENT_REFUND,
        Permission.ORDER_CREATE,
        Permission.ORDER_READ,
        Permission.ORDER_CANCEL,
        Permission.ADMIN_USERS_READ,
        Permission.ADMIN_USERS_WRITE,
        Permission.ADMIN_RECONCILIATION,
        Permission.ADMIN_AUDIT_READ,
    },
    "support": {
        Permission.SESSION_READ,
        Permission.PAYMENT_READ,
        Permission.ORDER_READ,
        Permission.ADMIN_AUDIT_READ,
    },
}


class TokenPayload:
    """JWT token payload structure."""

    def __init__(
        self,
        sub: str,
        token_type: str,
        permissions: List[str],
        exp: int,
        iat: int,
        jti: str,
    ):
        self.sub = sub
        self.token_type = token_type
        self.permissions = permissions
        self.exp = exp
        self.iat = iat
        self.jti = jti


class AuthService:
    """Authentication and authorization service."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._algorithm = "RS256" if self._settings.is_production else "HS256"
        self._secret_key = self._settings.jwt_secret_key
        self._access_token_expire = self._settings.jwt_access_token_expire_minutes * 60  # seconds
        self._refresh_token_expire = self._settings.jwt_refresh_token_expire_days * 24 * 60 * 60  # seconds

    def _get_secret(self) -> str:
        """Get JWT secret key."""
        if self._settings.is_production:
            # In production, use RS256 with private key from secrets manager
            return self._settings.jwt_private_key
        return self._secret_key

    def hash_password(self, password: str) -> str:
        """Hash password using bcrypt."""
        salt = bcrypt.gensalt(rounds=12)
        return bcrypt.hashpw(password.encode(), salt).decode()

    def verify_password(self, password: str, hashed: str) -> bool:
        """Verify password against bcrypt hash."""
        return bcrypt.checkpw(password.encode(), hashed.encode())

    def create_access_token(
        self,
        user_id: UUID,
        permissions: List[str],
        expires_delta: Optional[timedelta] = None,
    ) -> str:
        """Create JWT access token."""
        expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=15))
        jti = secrets.token_urlsafe(16)

        payload = {
            "sub": str(user_id),
            "type": TokenType.ACCESS,
            "permissions": permissions,
            "exp": int(expire.timestamp()),
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "jti": jti,
        }

        return jwt.encode(payload, self._get_secret(), algorithm=self._algorithm)

    def create_refresh_token(self, user_id: UUID) -> str:
        """Create JWT refresh token."""
        expire = datetime.now(timezone.utc) + timedelta(days=7)
        jti = secrets.token_urlsafe(16)

        payload = {
            "sub": str(user_id),
            "type": TokenType.REFRESH,
            "permissions": [],  # Refresh tokens don't need permissions
            "exp": int(expire.timestamp()),
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "jti": jti,
        }

        return jwt.encode(payload, self._get_secret(), algorithm=self._algorithm)

    def decode_token(self, token: str) -> TokenPayload:
        """Decode and validate JWT token."""
        try:
            payload = jwt.decode(
                token,
                self._get_secret(),
                algorithms=[self._algorithm],
                options={"verify_exp": True},
            )
        except jwt.ExpiredSignatureError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has expired",
            )
        except jwt.InvalidTokenError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token",
            )

        return TokenPayload(
            sub=payload["sub"],
            token_type=payload["type"],
            permissions=payload.get("permissions", []),
            exp=payload["exp"],
            iat=payload["iat"],
            jti=payload["jti"],
        )

    def create_tokens(self, user_id: UUID, role: str = "user") -> dict[str, str]:
        """Create both access and refresh tokens for a user."""
        permissions = list(ROLE_PERMISSIONS.get(role, set()))

        access_token = self.create_access_token(
            user_id=user_id,
            permissions=permissions,
        )
        refresh_token = self.create_refresh_token(user_id)

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": self._access_token_expire,
        }

    async def refresh_access_token(self, refresh_token: str) -> str:
        """Create new access token from refresh token."""
        payload = self.decode_token(refresh_token)

        if payload.token_type != TokenType.REFRESH:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token type",
            )

        # Check if refresh token is revoked (implement with Redis if needed)
        # For now, just issue new access token
        async with get_db_session() as db:
            user = await db.get(User, UUID(payload.sub))
            if not user or not user.is_active:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="User not found or inactive",
                )

        # Get user role from database
        role = "user"  # Default, should be fetched from user model
        permissions = list(ROLE_PERMISSIONS.get(role, set()))

        return self.create_access_token(
            user_id=UUID(payload.sub),
            permissions=permissions,
        )

    async def authenticate_user(
        self,
        db: AsyncSession,
        email: str,
        password: str,
    ) -> Optional[User]:
        """Authenticate user with email and password."""
        stmt = select(User).where(User.email == email.lower())
        result = await db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return None

        if not self.verify_password(password, user.hashed_password):
            return None

        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is disabled",
            )

        # Update last login
        user.last_login = datetime.now(timezone.utc)
        await db.commit()

        return user

    async def create_user(
        self,
        db: AsyncSession,
        email: str,
        password: str,
        full_name: Optional[str] = None,
        role: str = "user",
    ) -> User:
        """Create a new user."""
        # Check if email exists
        stmt = select(User).where(User.email == email.lower())
        result = await db.execute(stmt)
        if result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already registered",
            )

        # Hash password
        hashed_password = self.hash_password(password)

        user = User(
            email=email.lower(),
            hashed_password=hashed_password,
            full_name=full_name,
            role=role,
            is_active=True,
            is_verified=False,
        )

        db.add(user)
        await db.commit()
        await db.refresh(user)

        return user


# Global auth service instance
_auth_service: Optional[AuthService] = None


def get_auth_service() -> AuthService:
    """Get or create the global auth service instance."""
    global _auth_service
    if _auth_service is None:
        _auth_service = AuthService()
    return _auth_service


# FastAPI dependencies
security = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db_session),
    auth: AuthService = Depends(get_auth_service),
) -> User:
    """Get current authenticated user from JWT token."""
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = auth.decode_token(credentials.credentials)

    if payload.token_type != TokenType.ACCESS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
        )

    async with get_db_session() as db:
        user = await db.get(User, UUID(payload.sub))
        if not user or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found or inactive",
            )

        return user


async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db_session),
    auth: AuthService = Depends(get_auth_service),
) -> Optional[User]:
    """Get current user if authenticated, otherwise None."""
    if not credentials:
        return None

    try:
        return await get_current_user(credentials, db, auth)
    except HTTPException:
        return None


def require_permission(permission: str):
    """Dependency factory for permission-based access control."""

    async def permission_checker(
        user: User = Depends(get_current_user),
        auth: AuthService = Depends(get_auth_service),
    ) -> User:
        # Get user permissions from role
        role = getattr(user, "role", "user")
        user_permissions = ROLE_PERMISSIONS.get(role, set())

        if permission not in user_permissions:
            logger.warning(
                f"Permission denied: user {user.id} lacks {permission}",
                extra={"user_id": str(user.id), "required_permission": permission},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission}",
            )
        return user

    return permission_checker


def require_any_permission(*permissions: str):
    """Dependency factory for any-of permission check."""

    async def permission_checker(
        user: User = Depends(get_current_user),
    ) -> User:
        role = getattr(user, "role", "user")
        user_permissions = ROLE_PERMISSIONS.get(role, set())

        if not any(p in user_permissions for p in permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: requires one of {permissions}",
            )
        return user

    return permission_checker


def require_role(role: str):
    """Dependency factory for role-based access control."""

    async def role_checker(
        user: User = Depends(get_current_user),
    ) -> User:
        if getattr(user, "role", "user") != role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role: {role}",
            )
        return user

    return role_checker