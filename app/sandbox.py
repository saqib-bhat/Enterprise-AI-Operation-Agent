"""A small stand-in for a vendor's purchasing system, with its own API and its own table.

It creates one order per Idempotency-Key. The same key with the same order returns the first answer again.
"""
from __future__ import annotations

import hmac
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.config import settings
from app.database.connection import get_session
from app.database.models import SandboxOrder

sandbox = FastAPI(title="Sandbox purchasing service")


class Line(BaseModel):
    product_id: str = Field(min_length=1, max_length=32)
    quantity: int = Field(gt=0)
    unit_price: Decimal = Field(ge=0)


class Order(BaseModel):
    vendor_id: str = Field(min_length=1, max_length=32)
    warehouse: str = Field(min_length=1, max_length=50)
    total: Decimal = Field(ge=0)
    lines: list[Line] = Field(min_length=1, max_length=200)


@sandbox.post("/orders", status_code=201)
def create_order(
    order: Order,
    response: Response,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
    authorization: Annotated[str, Header()] = "",
):
    if not hmac.compare_digest(authorization.encode(), f"Bearer {settings.purchasing_api_key}".encode()):
        raise HTTPException(401, "A valid API key is required")
    if order.total != sum(line.quantity * line.unit_price for line in order.lines):
        raise HTTPException(422, "The total does not equal the sum of the lines")
    body = order.model_dump(mode="json")
    with get_session() as session, session.begin():
        new = session.scalar(
            insert(SandboxOrder)
            .values(request_key=idempotency_key, body=body, created_at=datetime.now(timezone.utc))
            .on_conflict_do_nothing(index_elements=[SandboxOrder.request_key])
            .returning(SandboxOrder.id))
        stored = session.scalars(select(SandboxOrder).where(SandboxOrder.request_key == idempotency_key)).one()
    if stored.body != body:
        raise HTTPException(409, "This key was already used for a different order")
    if new is None:
        response.status_code = 200
    return {"order_number": f"SBX-{stored.id:05d}"}
