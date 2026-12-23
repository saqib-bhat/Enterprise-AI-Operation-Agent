from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    Integer,
    String,
    Numeric,
    Date,
    DateTime,
    ForeignKey,
    Text,
    MetaData,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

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
    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(String(32), unique=True, nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    product_id = Column(String(32), nullable=False, index=True)
    product_name = Column(String(255))
    category = Column(String(100), index=True)
    quantity = Column(Integer, nullable=False)
    unit_price = Column(Numeric(14, 2), nullable=False)
    revenue = Column(Numeric(14, 2), nullable=False)
    region = Column(String(100))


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


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="status"),
        CheckConstraint("decided_by <> requested_by", name="not_own"),
    )
    id = Column(String(36), primary_key=True)
    action_type = Column(String(50), nullable=False)
    title = Column(String(200), nullable=False)
    payload = Column(JSON, nullable=False)
    status = Column(String(20), nullable=False)
    requested_by = Column(String(120), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, index=True)
    decided_by = Column(String(120))
    decision_reason = Column(Text)
    decided_at = Column(DateTime(timezone=True))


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
