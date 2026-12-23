"""Create the tables and load the CSV files into them.

Every row is checked before it is stored. A bad row is reported with its line
number and reason, and never stops or changes the good rows.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Inventory, Product, Sale, Stock, Vendor, VendorQuote

Text = Annotated[str, Field(min_length=1, max_length=255)]
Quantity = Annotated[int, Field(gt=0)]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


class _Row(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")


class VendorRow(_Row):
    vendor_id: Text
    vendor_name: Text
    category: Text
    location: Text
    contract_type: Text
    payment_terms: Text
    rating: Annotated[Decimal, Field(ge=0, le=5, decimal_places=2)]


class SaleRow(_Row):
    order_id: Text
    date: date
    product_id: Text
    product_name: Text
    category: Text
    quantity: Quantity
    unit_price: Money
    revenue: Money
    region: Text

    @model_validator(mode="after")
    def _adds_up(self) -> SaleRow:
        if self.quantity * self.unit_price != self.revenue:
            raise ValueError("revenue is not quantity times unit_price")
        return self


class InventoryRow(_Row):
    inventory_id: Text
    date: date
    product_id: Text
    product_name: Text
    category: Text
    quantity: Quantity
    unit_cost: Money
    total_cost: Money
    warehouse: Text
    vendor_id: Text

    @model_validator(mode="after")
    def _adds_up(self) -> InventoryRow:
        if self.quantity * self.unit_cost != self.total_cost:
            raise ValueError("total_cost is not quantity times unit_cost")
        return self


class ProductRow(_Row):
    product_id: Text
    product_name: Text
    category: Text
    reorder_point: Annotated[int, Field(ge=0)]
    max_stock: Quantity

    @model_validator(mode="after")
    def _levels_fit(self) -> ProductRow:
        if self.max_stock <= self.reorder_point:
            raise ValueError("max_stock is not above reorder_point")
        return self


class StockRow(_Row):
    product_id: Text
    warehouse: Text
    on_hand: Annotated[int, Field(ge=0)]


class QuoteRow(_Row):
    product_id: Text
    vendor_id: Text
    unit_price: Money


@dataclass
class LoadReport:
    """What happened to the rows of one CSV file."""
    loaded: int = 0
    rejected: list[str] = field(default_factory=list)


def _reason(error: ValidationError) -> str:
    return "; ".join(
        ": ".join(filter(None, [".".join(map(str, item["loc"])), item["msg"].removeprefix("Value error, ")]))
        for item in error.errors())


def _load(path: Path, session: Session, row_type: type[_Row], model: Any, *key: str) -> LoadReport:
    """Insert new rows, update known ones, and report the rows that fail their checks."""
    report = LoadReport()
    known = {tuple(getattr(item, name) for name in key): item for item in session.scalars(select(model))}
    seen: set[tuple[Any, ...]] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        for raw in reader:
            try:
                values = row_type.model_validate(raw).model_dump()
            except ValidationError as error:
                report.rejected.append(f"line {reader.line_num}: {_reason(error)}")
                continue
            identity = tuple(values[name] for name in key)
            if identity in seen:
                report.rejected.append(
                    f"line {reader.line_num}: {', '.join(key)} {', '.join(identity)} occurs twice")
                continue
            seen.add(identity)
            if identity in known:
                for name, value in values.items():
                    setattr(known[identity], name, value)
            else:
                session.add(model(**values))
            report.loaded += 1
    session.commit()
    return report


def load_vendors_from_csv(path: Path, session: Session) -> LoadReport:
    return _load(path, session, VendorRow, Vendor, "vendor_id")


def load_sales_from_csv(path: Path, session: Session) -> LoadReport:
    return _load(path, session, SaleRow, Sale, "order_id")


def load_inventory_from_csv(path: Path, session: Session) -> LoadReport:
    return _load(path, session, InventoryRow, Inventory, "inventory_id")


def load_products_from_csv(path: Path, session: Session) -> LoadReport:
    return _load(path, session, ProductRow, Product, "product_id")


def load_stock_from_csv(path: Path, session: Session) -> LoadReport:
    return _load(path, session, StockRow, Stock, "product_id", "warehouse")


def load_vendor_quotes_from_csv(path: Path, session: Session) -> LoadReport:
    return _load(path, session, QuoteRow, VendorQuote, "product_id", "vendor_id")
