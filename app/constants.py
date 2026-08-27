"""Centralized constants for AgentPay."""

# Webhook idempotency TTL (24 hours - matches Razorpay webhook retry window)
IDEMPOTENCY_TTL_SECONDS = 86400

# Default rate limit window (1 minute)
RATE_LIMIT_WINDOW_SECONDS = 60

# Session TTL defaults
DEFAULT_SESSION_TTL_SECONDS = 3600

# Cache TTL defaults
DEFAULT_CACHE_TTL_SECONDS = 300