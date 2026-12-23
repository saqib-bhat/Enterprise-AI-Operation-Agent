from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Column,
    Integer,
    String,
    Numeric,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Text,
    MetaData,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Use naming convention for easier migrations later
convention = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=convention)


class Vendor(Base):
    __tablename__ = "vendors"
    vendor_id = Column(String(32), primary_key=True)
    vendor_name = Column(String(255), nullable=False)
    category = Column(String(100))
    location = Column(String(100))
    contract_type = Column(String(50))
    payment_terms = Column(String(50))
    rating = Column(Numeric(3, 2))


class Sale(Base):
    __tablename__ = "sales"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    date: Mapped[date] = mapped_column(index=True)
    product_id: Mapped[str] = mapped_column(String(32), index=True)
    product_name: Mapped[str | None] = mapped_column(String(255))
    category: Mapped[str | None] = mapped_column(String(100), index=True)
    quantity: Mapped[int]
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    revenue: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    region: Mapped[str | None] = mapped_column(String(100))


class Inventory(Base):
    __tablename__ = "inventory"
    id = Column(Integer, primary_key=True, autoincrement=True)
    inventory_id = Column(String(32), unique=True, nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    product_id = Column(String(32), nullable=False, index=True)
    product_name = Column(String(255))
    category = Column(String(100), index=True)
    quantity = Column(Integer, nullable=False)
    unit_cost = Column(Numeric(14, 2), nullable=False)
    total_cost = Column(Numeric(14, 2), nullable=False)
    warehouse = Column(String(50))
    vendor_id = Column(String(32), nullable=False, index=True)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('viewer', 'requester', 'approver', 'admin')", name="role"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    # Demo accounts have no password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UserSession(Base):
    __tablename__ = "user_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class UsageCounter(Base):
    __tablename__ = "usage_counters"
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int]


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (CheckConstraint("reorder_point >= 0 AND max_stock > reorder_point", name="levels"),)
    product_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    product_name: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(100))
    # Both levels apply to each warehouse.
    reorder_point: Mapped[int]
    max_stock: Mapped[int]


class Stock(Base):
    __tablename__ = "stock"
    __table_args__ = (CheckConstraint("on_hand >= 0", name="on_hand"),)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.product_id"), primary_key=True)
    warehouse: Mapped[str] = mapped_column(String(50), primary_key=True)
    on_hand: Mapped[int]


class VendorQuote(Base):
    __tablename__ = "vendor_quotes"
    product_id: Mapped[str] = mapped_column(ForeignKey("products.product_id"), primary_key=True)
    vendor_id: Mapped[str] = mapped_column(ForeignKey("vendors.vendor_id"), primary_key=True)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'created', 'rejected', 'cancelled', 'failed', 'deleted')", name="status"),
        CheckConstraint("decided_by <> requested_by", name="not_own"),
        CheckConstraint(
            "status IN ('pending', 'deleted') OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)", name="decided"),
        CheckConstraint("(status = 'created') = (order_number IS NOT NULL)", name="created"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    # The purchasing service creates one order per key, however often it is asked.
    request_key: Mapped[str] = mapped_column(String(36), unique=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    version: Mapped[int]
    warehouse: Mapped[str] = mapped_column(String(50))
    vendor_id: Mapped[str] = mapped_column(ForeignKey("vendors.vendor_id"))
    requested_by: Mapped[str] = mapped_column(String(50), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(50))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int]
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    order_number: Mapped[str | None] = mapped_column(String(100))
    # Why the last attempt failed or why the order was cancelled.
    note: Mapped[str | None] = mapped_column(Text)

    vendor: Mapped[Vendor] = relationship()
    lines: Mapped[list[OrderLine]] = relationship(order_by="OrderLine.product_id", cascade="all, delete-orphan")
    events: Mapped[list[OrderEvent]] = relationship(order_by="OrderEvent.id", viewonly=True)

    @property
    def total(self) -> Decimal:
        return sum((line.quantity * line.unit_price for line in self.lines), Decimal(0))


class OrderLine(Base):
    """One product on an order, with the figures it was based on at the time of the draft."""
    __tablename__ = "order_lines"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity"),)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.product_id"), primary_key=True)
    quantity: Mapped[int]
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    on_hand: Mapped[int]
    on_order: Mapped[int]
    reorder_point: Mapped[int]
    max_stock: Mapped[int]
    units_sold: Mapped[int]
    quotes: Mapped[list[dict[str, Any]]] = mapped_column(JSON)

    product: Mapped[Product] = relationship()


class OrderEvent(Base):
    """The audit log. A database trigger refuses every change to a written line."""
    __tablename__ = "order_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor: Mapped[str] = mapped_column(String(50))
    event: Mapped[str] = mapped_column(String(30))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON)


class SandboxOrder(Base):
    """Orders as the sandbox purchasing service knows them. Only app/sandbox.py uses this table."""
    __tablename__ = "sandbox_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_key: Mapped[str] = mapped_column(String(100), unique=True)
    body: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RequestLog(Base):
    """One finished request, see app/monitoring.py. It never holds text that a person typed."""
    __tablename__ = "request_log"
    __table_args__ = (CheckConstraint("outcome IN ('ok', 'refused', 'rejected', 'error')", name="outcome"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(36), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    method: Mapped[str] = mapped_column(String(10))
    # The pattern, such as /orders/{order_id}, not the address that was asked for.
    route: Mapped[str] = mapped_column(String(100))
    status: Mapped[int]
    role: Mapped[str | None] = mapped_column(String(20))
    outcome: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(String(50))
    error_type: Mapped[str | None] = mapped_column(String(100))
    error_step: Mapped[str | None] = mapped_column(String(50))
    error_at: Mapped[str | None] = mapped_column(String(200))
    duration_ms: Mapped[float]
    steps: Mapped[dict[str, float]] = mapped_column(JSON)
    model_calls: Mapped[int]
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8))


class ModelReply(Base):
    """A reply of the language model. The key is a hash of the whole request, so no question is stored."""
    __tablename__ = "model_replies"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class LoadedFile(Base):
    """The content of each CSV file when it was last loaded."""
    __tablename__ = "loaded_files"
    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64))
