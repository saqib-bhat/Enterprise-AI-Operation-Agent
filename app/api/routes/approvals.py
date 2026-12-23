"""API for creating and deciding operational approval requests."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, Field, field_validator, model_validator

from app.api.access import allow
from app.approvals import store
from app.auth.store import CurrentUser

router = APIRouter(prefix="/approvals", tags=["approvals"])
RequestId = Annotated[str, Path(max_length=36, pattern=r"^[A-Za-z0-9-]+$")]


class ApprovalCreate(BaseModel):
    action_type: Literal["inventory_replenishment", "purchase_order"]
    title: str = Field(min_length=1, max_length=200)
    payload: dict[str, Any]

    @field_validator("title")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        if "\x00" in value:
            raise ValueError("Value contains a character that cannot be stored")
        return value

    @model_validator(mode="after")
    def validate_payload(self):
        try:
            serialized = json.dumps(self.payload, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("Payload must contain finite JSON values") from exc
        if len(serialized.encode("utf-8")) > 32_768:
            raise ValueError("Payload must be 32 KB or smaller")
        return self


class ApprovalDecision(BaseModel):
    decision: Literal["approved", "rejected"]
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        if "\x00" in value:
            raise ValueError("Value contains a character that cannot be stored")
        return value


Requester = Annotated[CurrentUser, Depends(allow("requester", "admin"))]
Reader = Annotated[CurrentUser, Depends(allow("requester", "approver", "admin"))]
Approver = Annotated[CurrentUser, Depends(allow("approver", "admin"))]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_approval(request: ApprovalCreate, user: Requester):
    return store.create_request(**request.model_dump(), requested_by=user.username)


@router.get("")
def list_approvals(
    user: Reader,
    status_filter: Literal["pending", "approved", "rejected"] | None = Query(default=None, alias="status"),
):
    """Approvers and admins see every request, requesters only their own."""
    return {"items": store.list_requests(status_filter, user.username if user.role == "requester" else None)}


@router.get("/{request_id}")
def get_approval(request_id: RequestId, user: Reader):
    item = store.get_request(request_id)
    if item is None or (user.role == "requester" and item["requested_by"] != user.username):
        raise HTTPException(status_code=404, detail="Approval request not found")
    return item


@router.post("/{request_id}/decision")
def decide_approval(request_id: RequestId, decision: ApprovalDecision, user: Approver):
    item = store.decide_request(request_id, **decision.model_dump(), reviewer=user.username)
    if item is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if item.get("own"):
        raise HTTPException(status_code=403, detail="You cannot decide your own request")
    if item.get("conflict"):
        raise HTTPException(status_code=409, detail="Approval request has already been decided")
    return item
