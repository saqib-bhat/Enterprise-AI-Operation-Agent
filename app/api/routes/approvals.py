"""Authenticated API for creating and deciding operational approval requests."""

from __future__ import annotations

import hmac
import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, HTTPException, Path, Query, status
from pydantic import BaseModel, Field, field_validator, model_validator

from app.approvals import store
from app.config import settings

router = APIRouter(prefix="/approvals", tags=["approvals"])
RequestId = Annotated[str, Path(max_length=36, pattern=r"^[A-Za-z0-9-]+$")]


class ApprovalCreate(BaseModel):
    action_type: Literal["inventory_replenishment", "purchase_order"]
    title: str = Field(min_length=1, max_length=200)
    payload: dict[str, Any]
    requested_by: str = Field(min_length=1, max_length=120)

    @field_validator("title", "requested_by")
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
    reviewer: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reviewer", "reason")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be blank")
        if "\x00" in value:
            raise ValueError("Value contains a character that cannot be stored")
        return value


def _require_token(authorization: str | None, expected: str | None, role: str) -> None:
    if not expected:
        token_name = "APPROVAL_API_TOKEN" if role == "reviewer" else "APPROVAL_SUBMIT_TOKEN"
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Approval {role} access is disabled until {token_name} is configured",
        )
    supplied = authorization or ""
    scheme, _, token = supplied.partition(" ")
    if scheme.casefold() != "bearer" or not token or not hmac.compare_digest(token, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"A valid approval {role} bearer token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_approval(
    request: ApprovalCreate,
    authorization: str | None = Header(default=None),
):
    _require_token(authorization, settings.approval_submit_token, "submission")
    return store.create_request(**request.model_dump())


@router.get("")
def list_approvals(
    status_filter: Literal["pending", "approved", "rejected"] | None = Query(default=None, alias="status"),
    authorization: str | None = Header(default=None),
):
    _require_token(authorization, settings.approval_api_token, "reviewer")
    return {"items": store.list_requests(status_filter)}


@router.get("/{request_id}")
def get_approval(request_id: RequestId, authorization: str | None = Header(default=None)):
    _require_token(authorization, settings.approval_api_token, "reviewer")
    item = store.get_request(request_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    return item


@router.post("/{request_id}/decision")
def decide_approval(
    request_id: RequestId,
    decision: ApprovalDecision,
    authorization: str | None = Header(default=None),
):
    _require_token(authorization, settings.approval_api_token, "reviewer")
    item = store.decide_request(request_id, **decision.model_dump())
    if item is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if item.get("conflict"):
        raise HTTPException(status_code=409, detail="Approval request has already been decided")
    return item