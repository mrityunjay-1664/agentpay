"""
Idempotency service for preventing duplicate operations.
Uses Redis with atomic SET NX for distributed idempotency.
"""

import json
import time
from typing import Any, Optional

from app.config import get_settings
from app.database import get_redis_client
from app.constants import IDEMPOTENCY_TTL_SECONDS


class IdempotencyService:
    """
    Distributed idempotency service using Redis.
    Provides atomic check-and-set for preventing duplicate operations.
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client = None

    async def get_client(self):
        """Get Redis client, initializing if needed."""
        if self._client is None:
            self._client = await get_redis_client()
        return self._client

    async def get(self, key: str) -> Optional[dict[str, Any]]:
        """Get cached idempotency result."""
        client = await self.get_client()
        data = await client.get(key)
        if data is None:
            return None
        return json.loads(data)

    async def set(self, key: str, value: dict[str, Any], ttl: int = IDEMPOTENCY_TTL_SECONDS) -> bool:
        """Set idempotency result with TTL."""
        data = json.dumps(value, default=str)
        client = await self.get_client()
        return await client.set(key, data, ex=ttl)

    async def check_and_set(self, key: str, value: dict[str, Any], ttl: int = IDEMPOTENCY_TTL_SECONDS) -> tuple[bool, Optional[dict[str, Any]]]:
        """
        Atomically check if key exists and set if not.
        Returns (is_new, existing_value).
        """
        # Use SET NX for atomic check-and-set
        serialized = json.dumps(value, default=str)
        client = await self.get_client()
        is_new = await client.set(key, json.dumps(value, default=str), nx=True, ex=IDEMPOTENCY_TTL_SECONDS)

        if not is_new:
            # Key already exists, get existing value
            existing = await self.get(key)
            return False, existing

        return True, None

    async def delete(self, key: str) -> bool:
        """Delete idempotency key."""
        client = await self.get_client()
        result = await client.delete(key)
        return result > 0

    async def exists(self, key: str) -> bool:
        """Check if idempotency key exists."""
        client = await self.get_client()
        return await client.exists(key) > 0

    # Convenience methods for common idempotency patterns

    def _make_key(self, prefix: str, identifier: str) -> str:
        """Create namespaced idempotency key."""
        return f"idempotency:{prefix}:{identifier}"

    async def check_chat_idempotency(self, session_id: str, message_hash: str) -> tuple[bool, Optional[dict]]:
        """Check idempotency for chat messages."""
        key = self._make_key("chat", f"{session_id}:{message_hash}")
        return await self.check_and_set(key, {"processed": True, "timestamp": time.time()})

    async def check_webhook_idempotency(self, event_id: str) -> tuple[bool, Optional[dict]]:
        """Check idempotency for webhook events."""
        key = self._make_key("webhook", event_id)
        return await self.check_and_set(key, {"processed": True, "timestamp": time.time()})

    async def check_payment_idempotency(self, session_id: str, operation: str) -> tuple[bool, Optional[dict]]:
        """Check idempotency for payment operations."""
        key = self._make_key("payment", f"{session_id}:{operation}")
        return await self.check_and_set(key, {"processed": True, "timestamp": time.time()})

    async def check_checkout_idempotency(self, session_id: str) -> tuple[bool, Optional[dict]]:
        """Check idempotency for checkout operations."""
        key = self._make_key("checkout", session_id)
        return await self.check_and_set(key, {"processed": True, "timestamp": time.time()})


# Global service instance
_idempotency_service: "IdempotencyService | None" = None


def get_idempotency_service() -> IdempotencyService:
    """Get or create the global idempotency service instance."""
    global _idempotency_service
    if _idempotency_service is None:
        _idempotency_service = IdempotencyService()
    return _idempotency_service


