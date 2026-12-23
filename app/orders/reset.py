"""Put a public demo back to its first state: no orders, and the sample stock."""
from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import text

from app.auth.limits import consume
from app.config import settings
from app.database import repository
from app.database.connection import get_session
from app.orders.store import lock_stock

logger = logging.getLogger(__name__)

_RAW = Path(__file__).resolve().parents[2] / "data" / "raw"


def reset_demo() -> None:
    with get_session() as session:
        # Nobody can draft or send an order meanwhile. The loaders commit, which ends the lock.
        lock_stock(session)
        # The audit log refuses deletion. Only this reset switches that off, inside one transaction.
        session.execute(text("ALTER TABLE order_events DISABLE TRIGGER order_events_append_only"))
        session.execute(text("TRUNCATE purchase_orders, order_lines, order_events, sandbox_orders RESTART IDENTITY"))
        session.execute(text("ALTER TABLE order_events ENABLE TRIGGER order_events_append_only"))
        repository.load_stock_from_csv(_RAW / "stock.csv", session)
        session.commit()


def reset_demo_if_due() -> None:
    # Counted per UTC day, so it runs once after midnight, or when the server next wakes up.
    if settings.demo_reset and consume("demo-reset", 1, 86_400):
        reset_demo()
        logger.info("demo_reset_completed")
