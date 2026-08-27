"""Redis service for session and cache management."""

import json
import time
from uuid import uuid4
from typing import Any, Generic, TypeVar

import redis.asyncio as redis
from pydantic import BaseModel

from app.config import get_settings
from app.database import get_redis_client

T = TypeVar("T", bound=BaseModel)


class RedisService:
    """Service for Redis operations with JSON serialization."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client: redis.Redis | None = None

    async def get_client(self) -> redis.Redis:
        """Get Redis client, initializing if needed."""
        if self._client is None:
            self._client = await get_redis_client()
        return self._client

    # Session Management
    async def save_session(self, session: "AgentSession") -> bool:
        """Save agent session to Redis."""
        from app.models.session import AgentSession

        key = f"{self._settings.session_key_prefix}{session.session_id}"
        data = session.model_dump_json()
        client = await self.get_client()
        return await client.set(key, data, ex=self._settings.session_ttl_seconds)

    async def get_session(self, session_id: str) -> "AgentSession | None":
        """Get agent session from Redis."""
        from app.models.session import AgentSession

        key = f"{self._settings.session_key_prefix}{session_id}"
        client = await self.get_client()
        data = await client.get(key)
        if data is None:
            return None
        return AgentSession.model_validate_json(data)

    async def delete_session(self, session_id: str) -> bool:
        """Delete agent session from Redis."""
        key = f"{self._settings.session_key_prefix}{session_id}"
        client = await self.get_client()
        result = await client.delete(key)
        return result > 0

    async def session_exists(self, session_id: str) -> bool:
        """Check if session exists."""
        key = f"{self._settings.session_key_prefix}{session_id}"
        client = await self.get_client()
        return await client.exists(key) > 0

    async def extend_session_ttl(self, session_id: str, ttl: int | None = None) -> bool:
        """Extend session TTL."""
        key = f"{self._settings.session_key_prefix}{session_id}"
        ttl = ttl or self._settings.session_ttl_seconds
        client = await self.get_client()
        return await client.expire(key, ttl)

    # Generic Cache Operations
    async def set_cache(self, key: str, value: BaseModel, ttl: int | None = None) -> bool:
        """Set cache entry with JSON serialization."""
        cache_key = f"{self._settings.cache_key_prefix}{key}"
        data = value.model_dump_json()
        ttl = ttl or self._settings.cache_ttl_seconds
        client = await self.get_client()
        return await client.set(cache_key, data, ex=ttl)

    async def get_cache(self, key: str, model: type[T]) -> T | None:
        """Get cache entry with JSON deserialization."""
        cache_key = f"{self._settings.cache_key_prefix}{key}"
        client = await self.get_client()
        data = await client.get(cache_key)
        if data is None:
            return None
        return model.model_validate_json(data)

    async def delete_cache(self, key: str) -> bool:
        """Delete cache entry."""
        cache_key = f"{self._settings.cache_key_prefix}{key}"
        client = await self.get_client()
        result = await client.delete(cache_key)
        return result > 0

    async def cache_exists(self, key: str) -> bool:
        """Check if cache entry exists."""
        cache_key = f"{self._settings.cache_key_prefix}{key}"
        client = await self.get_client()
        return await client.exists(cache_key) > 0

    # Rate Limiting - Sliding Window with Sorted Sets
    async def check_rate_limit(
        self,
        identifier: str,
        limit: int,
        window_seconds: int = 60,
    ) -> tuple[bool, int]:
        """
        Check rate limit using sliding window with sorted sets.
        Returns (allowed, remaining).
        """
        key = f"ratelimit:{identifier}"
        now = time.time()
        window_start = now - window_seconds

        # Remove expired entries
        client = await self.get_client()
        await client.zremrangebyscore(key, 0, window_start)

        # Count current requests in window
        current = await client.zcard(key)

        if current < limit:
            # Add current request with timestamp as score
            await client.zadd(key, {f"{now}:{uuid4().hex[:8]}": now})
            await client.expire(key, window_seconds + 1)
            remaining = limit - current - 1
            return True, remaining

        remaining = 0
        return False, remaining

    async def get_rate_limit_remaining(self, identifier: str, limit: int, window_seconds: int = 60) -> int:
        """Get remaining requests in current sliding window."""
        key = f"ratelimit:{identifier}"
        now = time.time()
        window_start = now - window_seconds

        # Remove expired entries
        client = await self.get_client()
        await client.zremrangebyscore(key, 0, window_start)

        current = await client.zcard(key)
        return max(0, limit - current)

    async def get_rate_limit_reset_time(self, identifier: str, window_seconds: int = 60) -> int | None:
        """Get Unix timestamp when the oldest request in window expires."""
        key = f"ratelimit:{identifier}"
        now = time.time()
        window_start = now - window_seconds

        # Remove expired entries first
        client = await self.get_client()
        await client.zremrangebyscore(key, 0, window_start)

        # Get oldest entry
        oldest = await client.zrange(key, 0, 0, withscores=True)
        if oldest:
            oldest_time = oldest[0][1]
            return int(oldest_time + window_seconds)
        return None

    # Pub/Sub for real-time updates
    async def publish(self, channel: str, message: dict[str, Any]) -> int:
        """Publish message to channel."""
        client = await self.get_client()
        return await client.publish(channel, json.dumps(message))

    async def subscribe(self, *channels: str) -> redis.client.PubSub:
        """Subscribe to channels."""
        client = await self.get_client()
        pubsub = client.pubsub()
        await pubsub.subscribe(*channels)
        return pubsub

    # Atomic operations for inventory reservation
    async def reserve_inventory(
        self,
        product_id: str,
        quantity: int,
        ttl_seconds: int = 300,
    ) -> bool:
        """
        Atomically reserve inventory using Redis Lua script.
        Returns True if reservation successful.
        """
        script = """
        local key = KEYS[1]
        local qty = tonumber(ARGV[1])
        local ttl = tonumber(ARGV[2])
        local current = redis.call('GET', key)
        if current == false then
            return 0
        end
        current = tonumber(current)
        if current >= qty then
            redis.call('DECRBY', key, qty)
            redis.call('EXPIRE', key, ttl)
            return 1
        else
            return 0
        end
        """
        key = f"inventory:{product_id}"
        client = await self.get_client()
        result = await client.eval(script, 1, key, quantity, ttl_seconds)
        return result == 1

    async def release_inventory(self, product_id: str, quantity: int) -> bool:
        """Release reserved inventory."""
        key = f"inventory:{product_id}"
        client = await self.get_client()
        await client.incrby(key, quantity)
        return True

    async def set_inventory(self, product_id: str, count: int, ttl: int | None = None) -> bool:
        """Set inventory count."""
        key = f"inventory:{product_id}"
        ttl = ttl or self._settings.cache_ttl_seconds
        client = await self.get_client()
        return await client.set(key, str(count), ex=ttl)

    async def get_inventory(self, product_id: str) -> int | None:
        """Get current inventory count."""
        key = f"inventory:{product_id}"
        client = await self.get_client()
        value = await client.get(key)
        return int(value) if value is not None else None


# Global service instance
_redis_service: RedisService | None = None


def get_redis_service() -> RedisService:
    """Get or create the global Redis service instance."""
    global _redis_service
    if _redis_service is None:
        _redis_service = RedisService()
    return _redis_service