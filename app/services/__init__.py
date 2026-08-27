"""Services package exports."""

from app.services.redis_service import get_redis_service
from app.services.selector_registry import get_selector_registry, MerchantSelectors, SelectorRegistry
from app.services.cache_service import get_cache_service, CacheService
from app.services.idempotency import get_idempotency_service, IdempotencyService
from app.services.razorpay_client import RazorpayClient
from app.services.logging import (
    get_logger,
    set_correlation_context,
    clear_correlation_context,
    LoggingMiddleware,
    log_agent_action,
    log_payment_event,
    log_webhook_event,
    log_merchant_action,
    log_scraper_action,
    logger,
)
from app.services.security import (
    ValidationPatterns,
    SecurityValidator,
    SecretsManager,
    RateLimiter,
    InputSanitizer,
    SECURITY_HEADERS,
    CSP_HEADER,
    generate_secure_token,
    generate_idempotency_key,
    validate_api_key,
    mask_sensitive_data,
)

__all__ = [
    "get_redis_service",
    "get_selector_registry",
    "get_cache_service",
    "get_idempotency_service",
    "get_logger",
    "set_correlation_context",
    "clear_correlation_context",
    "LoggingMiddleware",
    "log_agent_action",
    "log_payment_event",
    "log_webhook_event",
    "log_merchant_action",
    "log_scraper_action",
    "MerchantSelectors",
    "SelectorRegistry",
    "CacheService",
    "IdempotencyService",
    "RazorpayClient",
    "logger",
    "ValidationPatterns",
    "SecurityValidator",
    "SecretsManager",
    "RateLimiter",
    "InputSanitizer",
    "SECURITY_HEADERS",
    "CSP_HEADER",
    "generate_secure_token",
    "generate_idempotency_key",
    "validate_api_key",
    "mask_sensitive_data",
]