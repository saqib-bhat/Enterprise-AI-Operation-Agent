"""Storage for approval requests."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update

from app.database.connection import get_session
from app.database.models import ApprovalRequest

_FIELDS = [column.name for column in ApprovalRequest.__table__.columns]


def _serialize(item: ApprovalRequest) -> dict[str, Any]:
    values = {name: getattr(item, name) for name in _FIELDS}
    return {name: value.isoformat() if isinstance(value, datetime) else value for name, value in values.items()}


def create_request(*, action_type: str, title: str, payload: dict[str, Any], requested_by: str) -> dict[str, Any]:
    item = ApprovalRequest(
        id=str(uuid4()), action_type=action_type, title=title, payload=payload, status="pending",
        requested_by=requested_by, created_at=datetime.now(timezone.utc))
    with get_session() as session, session.begin():
        session.add(item)
    return _serialize(item)


def get_request(request_id: str) -> dict[str, Any] | None:
    with get_session() as session:
        item = session.get(ApprovalRequest, request_id)
        return _serialize(item) if item else None


def list_requests(status_filter: str | None = None, requested_by: str | None = None) -> list[dict[str, Any]]:
    query = select(ApprovalRequest).order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id)
    if status_filter:
        query = query.where(ApprovalRequest.status == status_filter)
    if requested_by:
        query = query.where(ApprovalRequest.requested_by == requested_by)
    with get_session() as session:
        return [_serialize(item) for item in session.scalars(query)]


def decide_request(request_id: str, *, decision: str, reviewer: str, reason: str) -> dict[str, Any] | None:
    """Record one decision on someone else's request.

    Of two reviewers who decide at the same time, only the first succeeds.
    """
    with get_session() as session, session.begin():
        item = session.scalar(
            update(ApprovalRequest)
            .where(ApprovalRequest.id == request_id, ApprovalRequest.status == "pending",
                   ApprovalRequest.requested_by != reviewer)
            .values(status=decision, decided_by=reviewer, decision_reason=reason,
                    decided_at=datetime.now(timezone.utc))
            .returning(ApprovalRequest))
        if item is None:
            existing = session.get(ApprovalRequest, request_id)
            if existing is None:
                return None
            return {"own": True} if existing.requested_by == reviewer else {"conflict": True}
        return _serialize(item)
