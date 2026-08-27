"""
Structured logging configuration for AgentPay.
Provides JSON-formatted logs with correlation IDs for distributed tracing.
"""

import json
import logging
import sys
import time
import uuid
from contextvars import ContextVar
from typing import Any, Optional
from datetime import datetime, timezone

from app.config import get_settings


# Context variables for correlation IDs
correlation_id_var: ContextVar[str] = ContextVar("correlation_id", default="")
session_id_var: ContextVar[str] = ContextVar("session_id", default="")
user_id_var: ContextVar[str] = ContextVar("user_id", default="")


class StructuredFormatter(logging.Formatter):
    """JSON formatter with correlation IDs and structured fields."""

    def format(self, record: logging.LogRecord) -> str:
        log_entry = {
            "timestamp": datetime.now(timezone.utc).isoformat() + "Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
        }

        # Add correlation IDs if present
        correlation_id = correlation_id_var.get()
        if correlation_id:
            log_entry["correlation_id"] = correlation_id

        session_id = session_id_var.get()
        if session_id:
            log_entry["session_id"] = session_id

        user_id = user_id_var.get()
        if user_id:
            log_entry["user_id"] = user_id

        # Add extra fields from record
        extra_fields = {
            k: v for k, v in record.__dict__.items()
            if k not in {
                "name", "msg", "args", "levelname", "levelno", "pathname",
                "filename", "module", "lineno", "funcName", "created",
                "msecs", "relativeCreated", "thread", "threadName",
                "processName", "process", "message", "exc_info", "exc_text", "stack_info"
            }
        }
        if extra_fields:
            log_entry["extra"] = extra_fields

        # Add exception info if present
        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_entry, ensure_ascii=False)


def get_logger(name: str) -> logging.Logger:
    """Get a configured logger instance."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(StructuredFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def set_correlation_context(
    correlation_id: Optional[str] = None,
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> None:
    """Set correlation context for current execution context."""
    if correlation_id is None:
        correlation_id = str(uuid.uuid4())
    correlation_id_var.set(correlation_id)
    if session_id:
        session_id_var.set(session_id)
    if user_id:
        user_id_var.set(user_id)


def clear_correlation_context() -> None:
    """Clear correlation context."""
    correlation_id_var.set("")
    session_id_var.set("")
    user_id_var.set("")


class LoggingMiddleware:
    """ASGI middleware for request/response logging with correlation IDs."""

    def __init__(self, app):
        self.app = app
        self.logger = get_logger("agentpay.request")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Generate correlation ID for this request
        correlation_id = str(uuid.uuid4())
        correlation_id_var.set(correlation_id)

        # Extract session/user from headers if present
        headers = dict(scope.get("headers", []))
        session_id = headers.get(b"x-session-id", b"").decode()
        if session_id:
            session_id_var.set(session_id)

        user_id = headers.get(b"x-user-id", b"").decode()
        if user_id:
            user_id_var.set(user_id)

        start_time = time.time()

        # Log request
        self.logger.info(
            "HTTP request started",
            extra={
                "http_method": scope["method"],
                "http_path": scope["path"],
                "http_query": scope.get("query_string", b"").decode(),
                "client_ip": scope.get("client", ("", 0))[0],
            },
        )

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                duration_ms = (time.time() - start_time) * 1000
                status_code = message["status"]
                self.logger.info(
                    "HTTP request completed",
                    extra={
                        "http_method": scope["method"],
                        "http_path": scope["path"],
                        "status_code": status_code,
                        "duration_ms": round(duration_ms, 2),
                    },
                )
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as e:
            duration_ms = (time.time() - start_time) * 1000
            self.logger.error(
                "HTTP request failed",
                extra={
                    "http_method": scope["method"],
                    "http_path": scope["path"],
                    "duration_ms": round(duration_ms, 2),
                    "error": str(e),
                },
                exc_info=True,
            )
            raise
        finally:
            correlation_id_var.set("")


def log_agent_action(
    logger: logging.Logger,
    action: str,
    session_id: Optional[str] = None,
    agent: Optional[str] = None,
    **kwargs: Any,
) -> None:
    """Log an agent action with structured context."""
    logger.info(
        f"Agent action: {action}",
        extra={
            "agent_action": action,
            "agent": agent,
            "session_id": session_id,
            **kwargs,
        },
    )


def log_payment_event(
    logger: logging.Logger,
    event: str,
    session_id: Optional[str] = None,
    payment_id: Optional[str] = None,
    amount: Optional[int] = None,
    currency: str = "INR",
    **kwargs: Any,
) -> None:
    """Log a payment event with structured context."""
    logger.info(
        f"Payment event: {event}",
        extra={
            "payment_event": event,
            "session_id": session_id,
            "payment_id": payment_id,
            "amount": amount,
            "currency": currency,
            **kwargs,
        },
    )


def log_webhook_event(
    logger: logging.Logger,
    event: str,
    session_id: Optional[str] = None,
    payment_id: Optional[str] = None,
    success: bool = True,
    **kwargs: Any,
) -> None:
    """Log a webhook event with structured context."""
    level = logging.INFO if success else logging.WARNING
    logger.log(
        level,
        f"Webhook event: {event}",
        extra={
            "webhook_event": event,
            "session_id": session_id,
            "payment_id": payment_id,
            "success": success,
            **kwargs,
        },
    )


def log_merchant_action(
    logger: logging.Logger,
    action: str,
    merchant_id: str,
    session_id: Optional[str] = None,
    **kwargs: Any,
) -> None:
    """Log a merchant API action with structured context."""
    logger.info(
        f"Merchant action: {action}",
        extra={
            "merchant_action": action,
            "merchant_id": merchant_id,
            "session_id": session_id,
            **kwargs,
        },
    )


def log_scraper_action(
    logger: logging.Logger,
    action: str,
    merchant_id: str,
    session_id: Optional[str] = None,
    **kwargs: Any,
) -> None:
    """Log a scraper action with structured context."""
    logger.info(
        f"Scraper action: {action}",
        extra={
            "scraper_action": action,
            "merchant_id": merchant_id,
            "session_id": session_id,
            **kwargs,
        },
    )


# Initialize default logger
logger = get_logger("agentpay")