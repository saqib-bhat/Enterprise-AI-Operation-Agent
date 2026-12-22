from __future__ import annotations
from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    Integer,
    String,
    Numeric,
    Date,
    DateTime,
    Text,
    MetaData,
)
from sqlalchemy.orm import DeclarativeBase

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
    __table_args__ = (CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="status"),)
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
