"""
Security utilities for AgentPay.
Input validation, secrets management, and security hardening.
"""

import re
import secrets
import time
from typing import Any, Optional
from urllib.parse import urlparse

from app.config import get_settings
from app.services.logging import get_logger, log_payment_event, log_webhook_event
from app.services.redis_service import get_redis_service


logger = get_logger("agentpay.security")


# Input validation patterns
class ValidationPatterns:
    """Common validation regex patterns."""

    # Indian phone: 10 digits, optionally starting with +91 or 0
    PHONE_IN = re.compile(r"^(?:\+91|0)?[6-9]\d{9}$")

    # Email (basic RFC 5322 compliant)
    EMAIL = re.compile(r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$")

    # Indian PIN code: 6 digits
    PIN_CODE = re.compile(r"^\d{6}$")

    # UPI ID: username@provider
    UPI_ID = re.compile(r"^[a-zA-Z0-9.\-_]{1,}@[a-zA-Z]{1,}$")

    # Amount in paise (positive integer)
    AMOUNT_PAISE = re.compile(r"^[1-9]\d*$")

    # UUID v4
    UUID_V4 = re.compile(
        r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
        re.IGNORECASE,
    )

    # Safe alphanumeric with basic punctuation (for names, addresses)
    SAFE_TEXT = re.compile(r"^[a-zA-Z0-9\s\.\,\-\_\'\"]{1,255}$")

    # URL (basic)
    URL = re.compile(
        r"^https?://[a-zA-Z0-9\-\.]+\.[a-zA-Z]{2,}(?:/.*)?$"
    )


class SecurityValidator:
    """Input validation and sanitization."""

    @staticmethod
    def validate_phone(phone: str) -> str:
        """Validate and normalize Indian phone number."""
        cleaned = re.sub(r"[\s\-\+]", "", phone)
        if not ValidationPatterns.PHONE_IN.match(cleaned):
            raise ValueError(f"Invalid Indian phone number: {phone}")
        # Normalize to 10 digits
        if cleaned.startswith("91") and len(cleaned) == 12:
            cleaned = cleaned[2:]
        elif cleaned.startswith("0") and len(cleaned) == 11:
            cleaned = cleaned[1:]
        return cleaned

    @staticmethod
    def validate_email(email: str) -> str:
        """Validate email address."""
        if not ValidationPatterns.EMAIL.match(email):
            raise ValueError(f"Invalid email: {email}")
        return email.lower()

    @staticmethod
    def validate_pin_code(pin: str) -> str:
        """Validate Indian PIN code."""
        if not ValidationPatterns.PIN_CODE.match(pin):
            raise ValueError(f"Invalid PIN code: {pin}")
        return pin

    @staticmethod
    def validate_upi_id(upi: str) -> str:
        """Validate UPI ID."""
        if not ValidationPatterns.UPI_ID.match(upi):
            raise ValueError(f"Invalid UPI ID: {upi}")
        return upi

    @staticmethod
    def validate_amount(amount: int) -> int:
        """Validate amount in paise."""
        if not isinstance(amount, int) or amount <= 0:
            raise ValueError(f"Amount must be positive integer (paise): {amount}")
        if amount > 10_000_000:  # ₹1L limit
            raise ValueError(f"Amount exceeds maximum limit: {amount}")
        return amount

    @staticmethod
    def validate_uuid(uuid_str: str) -> str:
        """Validate UUID v4."""
        if not ValidationPatterns.UUID_V4.match(uuid_str):
            raise ValueError(f"Invalid UUID: {uuid_str}")
        return uuid_str.lower()

    @staticmethod
    def validate_safe_text(text: str, max_len: int = 255) -> str:
        """Validate safe text input (name, address, etc.)."""
        if not text or len(text) > max_len:
            raise ValueError(f"Text must be 1-{max_len} characters")
        if not ValidationPatterns.SAFE_TEXT.match(text):
            raise ValueError(f"Text contains invalid characters: {text}")
        return text.strip()

    @staticmethod
    def validate_url(url: str) -> str:
        """Validate URL."""
        if not ValidationPatterns.URL.match(url):
            raise ValueError(f"Invalid URL: {url}")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"URL must use HTTP or HTTPS: {url}")
        return url

    @staticmethod
    def sanitize_filename(filename: str) -> str:
        """Sanitize filename for safe storage."""
        # Remove path traversal attempts
        filename = filename.replace("..", "").replace("/", "").replace("\\", "")
        # Keep only safe characters
        filename = re.sub(r"[^a-zA-Z0-9\.\-\_]", "_", filename)
        return filename[:255]


class SecretsManager:
    """Secure secrets management."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._cache: dict[str, str] = {}

    def get_secret(self, key: str, default: Optional[str] = None) -> str:
        """Get secret from environment with validation."""
        value = self._settings.__dict__.get(key) or default
        if value is None:
            raise ValueError(f"Required secret not configured: {key}")
        return value

    def get_razorpay_credentials(self) -> tuple[str, str]:
        """Get Razorpay credentials with sandbox support."""
        settings = get_settings()
        if settings.razorpay_sandbox:
            key_id = settings.razorpay_sandbox_key_id or settings.razorpay_key_id
            key_secret = settings.razorpay_sandbox_key_secret or settings.razorpay_key_secret
        else:
            key_id = settings.razorpay_key_id
            key_secret = settings.razorpay_key_secret

        if not key_id or not key_secret:
            raise ValueError("Razorpay credentials not configured")

        return key_id, key_secret

    def get_webhook_secret(self) -> str:
        """Get webhook secret."""
        settings = get_settings()
        if settings.razorpay_sandbox:
            secret = settings.razorpay_sandbox_webhook_secret or settings.razorpay_webhook_secret
        else:
            secret = settings.razorpay_webhook_secret

        if not secret:
            raise ValueError("Webhook secret not configured")
        return secret

    def rotate_api_key(self, key_name: str, length: int = 32) -> str:
        """Generate new API key."""
        return secrets.token_urlsafe(length)

    def hash_secret(self, secret: str) -> str:
        """Hash a secret for storage (not for passwords - use bcrypt)."""
        import hashlib
        return hashlib.sha256(secret.encode()).hexdigest()


class RateLimiter:
    """Advanced rate limiting with multiple strategies."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._redis_service = get_redis_service()

    async def _get_redis_client(self):
        """Get Redis client from service."""
        return await get_redis_service().get_client()

    async def check_rate_limit(
        self,
        identifier: str,
        limit: int,
        window_seconds: int = 60,
        strategy: str = "sliding_window",
    ) -> tuple[bool, int, Optional[int]]:
        """
        Check rate limit.
        Returns (allowed, remaining, reset_time).
        """
        key = f"ratelimit:{identifier}"
        now = time.time()
        window_start = now - window_seconds
        client = await self._get_redis_client()

        if strategy == "sliding_window":
            # Remove expired entries
            await client.zremrangebyscore(key, 0, window_start)

            # Count current requests
            current = await client.zcard(key)

            if current < limit:
                # Add current request
                await client.zadd(key, {f"{now}:{secrets.token_hex(4)}": now})
                await client.expire(key, window_seconds + 1)
                remaining = limit - current - 1
                return True, remaining, int(now + window_seconds)

            # Get oldest request for retry-after
            oldest = await client.zrange(key, 0, 0, withscores=True)
            reset_time = int(oldest[0][1] + window_seconds) if oldest else int(now + window_seconds)
            return False, 0, reset_time

        elif strategy == "fixed_window":
            # Simple fixed window using INCR
            current = await client.incr(key)
            if current == 1:
                await client.expire(key, window_seconds)

            if current <= limit:
                return True, limit - current, int(now + window_seconds)
            return False, 0, int(now + window_seconds)

        raise ValueError(f"Unknown rate limit strategy: {strategy}")


class InputSanitizer:
    # Sanitize inputs for safe processing.

    # HTML entities to escape
    HTML_ENTITIES = {
        "&": "&",
        "<": "<",
        ">": ">",
        '"': '"',
        "'": "'",
        "/": "&#x2F;",
    }

    @staticmethod
    def escape_html(text: str) -> str:
        # Escape HTML entities.
        for char, entity in InputSanitizer.HTML_ENTITIES.items():
            text = text.replace(char, entity)
        return text

    @staticmethod
    def strip_html(text: str) -> str:
        # Strip HTML tags.
        return re.sub(r"<[^>]+>", "", text)

    @staticmethod
    def normalize_whitespace(text: str) -> str:
        # Normalize whitespace.
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def truncate(text: str, max_len: int = 255, suffix: str = "...") -> str:
        # Truncate text to max length.
        if len(text) <= max_len:
            return text
        return text[:max_len - len(suffix)] + suffix


# Security headers middleware additions
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "X-XSS-Protection": "1; mode=block",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}

# CSP for production (adjust for your needs)
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https:; "
    "font-src 'self' https://cdn.jsdelivr.net; "
    "connect-src 'self' https://api.razorpay.com https://api.sandbox.razorpay.com; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


# Generate secure random tokens
def generate_secure_token(length: int = 32) -> str:
    # Generate cryptographically secure random token.
    return secrets.token_urlsafe(length)


def generate_idempotency_key(prefix: str, identifier: str) -> str:
    # Generate idempotency key with timestamp and random component.
    import hashlib
    timestamp = str(int(time.time() * 1000))
    random_part = secrets.token_hex(8)
    data = f"{prefix}:{identifier}:{timestamp}:{random_part}"
    return hashlib.sha256(data.encode()).hexdigest()[:32]


# API key validation
def validate_api_key(api_key: str, valid_keys: list[str]) -> bool:
    # Validate API key using constant-time comparison.
    if not api_key:
        return False
    for key in valid_keys:
        if secrets.compare_digest(api_key, key):
            return True
    return False


# Mask sensitive data in logs
def mask_sensitive_data(data: dict[str, Any], sensitive_keys: Optional[list[str]] = None) -> dict[str, Any]:
    # Mask sensitive fields in dictionary for logging.
    if sensitive_keys is None:
        sensitive_keys = [
            "password", "secret", "key", "token", "password",
            "card_number", "cvv", "pin", "otp", "api_key",
            "razorpay_key", "razorpay_secret", "webhook_secret"
        ]

    masked = {}
    for key, value in data.items():
        if any(sensitive in key.lower() for sensitive in sensitive_keys):
            if isinstance(value, str) and len(value) > 4:
                masked[key] = value[:2] + "*" * (len(value) - 4) + value[-2:]
            else:
                masked[key] = "****"
        elif isinstance(value, dict):
            masked[key] = mask_sensitive_data(value, sensitive_keys)
        elif isinstance(value, list):
            masked[key] = [
                mask_sensitive_data(item, sensitive_keys) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            masked[key] = value
    return masked