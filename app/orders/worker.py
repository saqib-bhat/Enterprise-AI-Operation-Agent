"""Send approved orders to the purchasing service, and look for low stock on a schedule.

The orders table is the queue. An approved order whose time has come is claimed for a minute, so a crash in the
middle only delays it. The purchasing service gets the same key on every attempt and creates one order per key.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from threading import Event, Thread
from typing import Any

import requests
from sqlalchemy import select

from app.auth.limits import consume
from app.config import settings
from app.database.connection import get_session
from app.database.models import PurchaseOrder
from app.orders.reset import reset_demo_if_due
from app.orders.rules import LOWEST_RATING
from app.orders.store import SCHEDULE, draft_low_stock, lock_stock, log, now, positions

logger = logging.getLogger(__name__)

ACTOR = "system:worker"
MAX_ATTEMPTS = 5
CLAIM_SECONDS = 60
TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class Job:
    order_id: int
    key: str
    body: dict[str, Any]


def _problem(session, order: PurchaseOrder) -> str | None:
    """Say why an approved order no longer fits. Stock may have arrived while it waited."""
    stock = {item.product_id: item for item in positions(session, order.requested_by, order.warehouse, without_order=order.id)}
    for line in order.lines:
        item = stock[line.product_id]
        if not item.low:
            return f"{item.product_name} is no longer low"
        if line.quantity > item.room:
            return f"{item.product_name} would exceed its maximum stock"
    if order.vendor.rating is None or order.vendor.rating < LOWEST_RATING:
        return f"{order.vendor.vendor_name} is now rated below {LOWEST_RATING}"
    return None


def _claim() -> Job | None:
    with get_session() as session, session.begin():
        # Taken before the row, in the same order as an edit does, so that the two cannot block each other.
        lock_stock(session)
        order = session.scalar(
            select(PurchaseOrder)
            .where(PurchaseOrder.status == "approved", PurchaseOrder.next_attempt_at <= now())
            .order_by(PurchaseOrder.next_attempt_at).limit(1)
            .with_for_update(skip_locked=True))
        if order is None:
            return None
        # Once it was sent, the vendor may have it. Then only the vendor's answer decides, not the stock.
        if order.sent_at is None:
            problem = _problem(session, order)
            if problem:
                order.status, order.note = "cancelled", problem
                log(session, order, ACTOR, "cancelled", reason=problem)
                return Job(order.id, "", {})
            order.sent_at = now()
        order.attempts += 1
        order.next_attempt_at = now() + timedelta(seconds=CLAIM_SECONDS)
        log(session, order, ACTOR, "sent", attempt=order.attempts)
        return Job(order.id, order.request_key, {
            "vendor_id": order.vendor_id, "warehouse": order.warehouse, "total": str(order.total),
            "lines": [{"product_id": line.product_id, "quantity": line.quantity, "unit_price": str(line.unit_price)}
                      for line in order.lines]})


def _send(job: Job) -> tuple[str | None, str | None, bool]:
    """Return the order number, or an error and whether another attempt can help."""
    try:
        reply = requests.post(
            f"{settings.purchasing_url.rstrip('/')}/orders", json=job.body, timeout=TIMEOUT_SECONDS,
            headers={"Authorization": f"Bearer {settings.purchasing_api_key}", "Idempotency-Key": job.key})
        if reply.status_code in (200, 201):
            return str(reply.json()["order_number"]), None, False
    except requests.Timeout:
        return None, "The purchasing service did not answer in time", True
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return None, "The purchasing service could not be reached or sent an unreadable answer", True
    again = reply.status_code == 429 or reply.status_code >= 500
    return None, f"The purchasing service answered with status {reply.status_code}", again


def _finish(job: Job, number: str | None, error: str | None, again: bool) -> None:
    with get_session() as session, session.begin():
        order = session.get_one(PurchaseOrder, job.order_id, with_for_update=True)
        if order.status != "approved":
            return
        order.note = error
        if number:
            order.status, order.order_number = "created", number
            log(session, order, ACTOR, "created", order_number=number)
        elif again and order.attempts < MAX_ATTEMPTS:
            wait = 5 * 2 ** order.attempts
            order.next_attempt_at = now() + timedelta(seconds=wait)
            log(session, order, ACTOR, "attempt_failed", error=error, next_attempt_in_seconds=wait)
        else:
            order.status = "failed"
            log(session, order, ACTOR, "failed", error=error)


def send_next() -> bool:
    """Handle one waiting order. Return False if there is none."""
    job = _claim()
    if job is None:
        return False
    if job.key:
        _finish(job, *_send(job))
    return True


def check_stock_if_due() -> None:
    hours = settings.low_stock_check_hours
    # The counter is shared, so several server processes still run one check per period.
    if hours and consume("low-stock-check", 1, hours * 3600):
        orders = draft_low_stock(SCHEDULE)["orders"]
        logger.info("low_stock_check drafted=%d", len(orders))


def _run(stop: Event) -> None:
    while not stop.wait(2):
        try:
            reset_demo_if_due()
            check_stock_if_due()
            while not stop.is_set() and send_next():
                pass
        except Exception as error:
            # The next round tries again, for example after the database was restarted.
            logger.error("order_worker_failed category=%s", type(error).__name__)
            stop.wait(10)


def start() -> Event:
    """Run the worker in the background. Set the returned event to stop it."""
    stop = Event()
    Thread(target=_run, args=(stop,), name="order-worker", daemon=True).start()
    return stop
