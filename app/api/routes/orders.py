"""Draft, review and decide purchase orders."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel, Field, field_validator

from app.api.access import allow
from app.auth.store import CurrentUser
from app.orders import store

router = APIRouter(prefix="/orders", tags=["orders"])

OrderId = Annotated[int, Path(ge=1, le=2_147_483_647)]
Requester = Annotated[CurrentUser, Depends(allow("requester", "admin"))]
Reader = Annotated[CurrentUser, Depends(allow("requester", "approver", "admin"))]
Approver = Annotated[CurrentUser, Depends(allow("approver", "admin"))]
Status = Literal["pending", "approved", "created", "rejected", "cancelled", "failed"]


class DraftRequest(BaseModel):
    warehouse: str | None = Field(default=None, min_length=1, max_length=50)


class OrderEdit(BaseModel):
    version: int
    quantities: dict[str, Annotated[int, Field(ge=0, le=1_000_000)]] = Field(min_length=1, max_length=200)


class OrderDecision(BaseModel):
    version: int
    decision: Literal["approved", "rejected"]
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        if "\x00" in value:
            raise ValueError("Value contains a character that cannot be stored")
        return value


@router.post("/drafts", status_code=status.HTTP_201_CREATED)
def draft_orders(request: DraftRequest, user: Requester):
    """Draft orders for everything that is low, in one warehouse or in all of them."""
    if request.warehouse and request.warehouse not in store.warehouses():
        raise HTTPException(404, "Warehouse not found")
    return store.draft_low_stock(user.username, request.warehouse)


@router.get("")
def list_orders(user: Reader, status: Status | Literal["decided"] | None = None):
    """Approvers and admins see every order of their side, requesters only their own.

    Demo visitors are one side and real users the other. "decided" gives the latest decision first.
    """
    return {"items": store.list_orders(user.username, status, own_only=user.role == "requester")}


@router.get("/{order_id}")
def get_order(order_id: OrderId, user: Reader):
    return store.get_order(order_id, user.username, own_only=user.role == "requester")


@router.patch("/{order_id}")
def edit_order(order_id: OrderId, change: OrderEdit, user: Requester):
    return store.edit_order(order_id, user.username, change.version, change.quantities)


@router.delete("/{order_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_order(order_id: OrderId, version: int, user: Reader) -> None:
    """Delete a draft. Requesters can delete only their own."""
    store.delete_order(order_id, user.username, version, own_only=user.role == "requester")


@router.post("/{order_id}/decision")
def decide_order(order_id: OrderId, decision: OrderDecision, user: Approver):
    return store.decide_order(order_id, user.username, **decision.model_dump())


@router.post("/{order_id}/retry")
def retry_order(order_id: OrderId, user: Approver):
    return store.retry_order(order_id, user.username)
