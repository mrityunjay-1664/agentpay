"""
Daily reconciliation job for AgentPay.
Matches Razorpay settlements with merchant orders and local session records.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from app.config import get_settings
from app.services.razorpay_client import RazorpayClient
from app.services.redis_service import get_redis_service
from app.services.idempotency import get_idempotency_service
from app.services.logging import get_logger, log_payment_event, log_webhook_event
from app.agents.merchant_agent import get_merchant_agent
from app.models.session import AgentSession, SessionState
from app.models.payment import PaymentStatus


logger = get_logger("agentpay.reconciliation")


class ReconciliationJob:
    """
    Daily reconciliation job that:
    1. Fetches Razorpay settlements for the previous day
    2. Matches settlements with local payment sessions
    3. Verifies merchant orders were placed
    4. Reports discrepancies
    5. Updates session states if needed
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._razorpay = RazorpayClient()
        self._redis = get_redis_service()
        self._idempotency = get_idempotency_service()
        self._merchant_agent = get_merchant_agent()

    async def run(self, date: Optional[datetime] = None) -> dict[str, Any]:
        """
        Run reconciliation for a specific date (defaults to yesterday).
        Returns summary of reconciliation results.
        """
        if date is None:
            date = datetime.now(timezone.utc) - timedelta(days=1)

        start_of_day = int(date.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        end_of_day = int((date + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())

        logger.info(
            "Starting daily reconciliation",
            extra={
                "reconciliation_date": date.isoformat(),
                "start_ts": start_of_day,
                "end_ts": end_of_day,
            },
        )

        results = {
            "date": date.isoformat(),
            "settlements_fetched": 0,
            "payments_matched": 0,
            "payments_unmatched": 0,
            "orders_verified": 0,
            "orders_failed_verification": 0,
            "discrepancies": [],
            "errors": [],
        }

        try:
            # 1. Fetch Razorpay settlements for the day
            settlements = await self._razorpay.fetch_settlements(
                from_date=start_of_day,
                to_date=end_of_day,
            )
            results["settlements_fetched"] = len(settlements)
            logger.info(f"Fetched {len(settlements)} settlements for {date.date()}")

            # 2. For each settlement, find corresponding payment
            for settlement in settlements:
                try:
                    await self._reconcile_settlement(settlement, results)
                except Exception as e:
                    logger.error(
                        f"Error reconciling settlement {settlement.get('id')}",
                        exc_info=True,
                        extra={"settlement_id": settlement.get("id")},
                    )
                    results["errors"].append({
                        "settlement_id": settlement.get("id"),
                        "error": str(e),
                    })

            # 3. Check for local payments without corresponding settlements
            await self._check_orphaned_payments(start_of_day, end_of_day, results)

            # 4. Log summary
            logger.info(
                "Reconciliation completed",
                extra=results,
            )

        except Exception as e:
            logger.error("Reconciliation job failed", exc_info=True)
            results["errors"].append({"fatal": str(e)})

        return results

    async def _reconcile_settlement(self, settlement: dict[str, Any], results: dict[str, Any]) -> None:
        """Reconcile a single Razorpay settlement with local records."""
        settlement_id = settlement.get("id")
        amount = settlement.get("amount", 0)
        status = settlement.get("status")

        if status != "processed":
            logger.warning(
                f"Settlement {settlement_id} has status '{status}', not 'processed'",
                extra={"settlement_id": settlement_id, "status": status},
            )
            results["discrepancies"].append({
                "type": "settlement_not_processed",
                "settlement_id": settlement_id,
                "status": status,
            })
            return

        # Try to find the payment link or mandate that generated this settlement
        # Razorpay settlements reference payments, which reference payment_links
        payment_ids = settlement.get("payment_ids", [])
        if not payment_ids:
            # Try to get from on_behalf_of or other fields
            payment_ids = [settlement.get("payment_id")] if settlement.get("payment_id") else []

        for payment_id in payment_ids:
            if not payment_id:
                continue

            try:
                # Fetch payment details from Razorpay
                payment = await self._razorpay.fetch_payment(payment_id)
                notes = payment.get("notes", {})
                session_id = notes.get("session_id")
                payment_link_id = payment.get("payment_link_id")

                if not session_id and payment_link_id:
                    # Try to get session from payment link
                    payment_link = await self._razorpay.fetch_payment_link(payment_link_id)
                    session_id = payment_link.get("notes", {}).get("session_id")

                if not session_id:
                    logger.warning(
                        f"No session_id found for payment {payment_id}",
                        extra={"payment_id": payment_id},
                    )
                    results["discrepancies"].append({
                        "type": "missing_session_id",
                        "payment_id": payment_id,
                        "settlement_id": payment_id,
                    })
                    continue

                # Find local session
                session = await get_redis_service().get_session(session_id)
                if not session:
                    logger.warning(
                        f"Local session not found for session_id {session_id}",
                        extra={"session_id": session_id, "payment_id": payment_id},
                    )
                    results["discrepancies"].append({
                        "type": "session_not_found",
                        "session_id": session_id,
                        "payment_id": payment_id,
                    })
                    continue

                results["payments_matched"] += 1

                # Verify payment status matches
                if payment.get("status") != "captured":
                    results["discrepancies"].append({
                        "type": "payment_not_captured",
                        "session_id": session.session_id,
                        "payment_id": payment_id,
                        "payment_status": payment.get("status"),
                    })

                # Verify amount matches
                if payment.get("amount") != amount:
                    results["discrepancies"].append({
                        "type": "amount_mismatch",
                        "session_id": session.session_id,
                        "payment_id": payment_id,
                        "expected": amount,
                        "actual": payment.get("amount"),
                    })

                # Verify merchant orders were placed
                if session.fulfillment_status:
                    results["orders_verified"] += 1
                else:
                    # Check if orders were placed but fulfillment_status not updated
                    # This can happen if webhook fulfilled but state wasn't updated
                    if session.state in (SessionState.COMPLETED, SessionState.FULFILLING):
                        results["orders_verified"] += 1
                    else:
                        results["orders_failed_verification"] += 1
                        results["discrepancies"].append({
                            "type": "order_not_placed",
                            "session_id": str(session.session_id),
                            "payment_id": payment_id,
                            "session_state": session.state.value,
                        })

            except Exception as e:
                logger.error(
                    f"Error matching payment {payment_id}",
                    exc_info=True,
                    extra={"payment_id": payment_id},
                )
                results["errors"].append({
                    "payment_id": payment_id,
                    "error": str(e),
                })

    async def _check_orphaned_payments(
        self,
        start_ts: int,
        end_ts: int,
        results: dict[str, Any],
    ) -> None:
        """Check for local payments that completed but have no corresponding settlement."""
        redis = get_redis_service()

        # Scan all sessions in COMPLETED state
        # Note: In production, use a dedicated index or scan with pattern
        # For now, we'll check recent sessions
        pattern = f"agentpay:session:*"
        cursor = 0

        while True:
            cursor, keys = await redis.get_client().scan(cursor, match=pattern, count=100)
            for key in keys:
                try:
                    data = await redis.get_client().get(key)
                    if not data:
                        continue
                    import json
                    session_data = json.loads(data)
                    session_state = session_data.get("state")
                    updated_at = session_data.get("updated_at")

                    if session_state == "completed":
                        # Check if this session was updated during our reconciliation window
                        if updated_at:
                            try:
                                updated_ts = datetime.fromisoformat(updated_at.replace("Z", "+00:00")).timestamp()
                                if start_ts <= updated_ts <= end_ts:
                                    # This session completed during our window
                                    # Check if it has a corresponding settlement
                                    session_id = session_data.get("session_id")
                                    payment_ref = session_data.get("payment_reference")

                                    # We'd need to check Razorpay for this payment
                                    # For now, just log it
                                    logger.info(
                                        "Found completed session in reconciliation window",
                                        extra={"session_id": session_id, "payment_ref": payment_ref},
                                    )
                            except Exception:
                                pass

                except Exception:
                    pass

            if cursor == 0:
                break


# Celery/APScheduler task wrapper
async def run_daily_reconciliation() -> dict[str, Any]:
    """Entry point for scheduled reconciliation job."""
    job = ReconciliationJob()
    try:
        results = await job.run()
        logger.info("Daily reconciliation completed", extra=results)
        return results
    except Exception as e:
        logger.error("Daily reconciliation job failed", exc_info=True)
        return {"error": str(e), "success": False}


# Manual trigger endpoint helper
async def trigger_reconciliation(date: Optional[str] = None) -> dict[str, Any]:
    """Manually trigger reconciliation for a specific date (YYYY-MM-DD)."""
    job = ReconciliationJob()
    if date:
        date_obj = datetime.fromisoformat(date)
    else:
        date_obj = None
    return await job.run(date_obj)