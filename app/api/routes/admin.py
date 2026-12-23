"""Figures for the dashboard. Only admins can see them."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, text

from app import monitoring
from app.api.access import allow
from app.config import settings
from app.database.connection import get_session
from app.database.models import RequestLog

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(allow("admin"))])

Hours = Annotated[int, Query(ge=1, le=monitoring.KEEP_DAYS * 24)]
# About as many bars as fit side by side.
_BUCKET_MINUTES = {24: 60, 168: 360, 720: 1440}

_FIGURES = """
    count(*) AS requests,
    count(*) FILTER (WHERE outcome = 'ok') AS ok,
    count(*) FILTER (WHERE outcome = 'refused') AS refused,
    count(*) FILTER (WHERE outcome = 'rejected') AS rejected,
    count(*) FILTER (WHERE outcome = 'error') AS errors,
    round(percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms)) AS median_ms,
    round(percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms)) AS p95_ms"""


def _rows(session, query: str, **values: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(query), values).mappings()]


@router.get("/metrics")
def metrics(hours: Hours = 24) -> dict[str, Any]:
    """Summarise the requests of the last hours. Response times, refusals and cost are about questions only."""
    monitoring.flush()
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    minutes = next((size for limit, size in _BUCKET_MINUTES.items() if hours <= limit), 1440)
    with get_session() as session:
        questions = _rows(session, f"""
            SELECT {_FIGURES}, coalesce(sum(model_calls), 0) AS model_calls,
                   coalesce(sum(input_tokens), 0) AS input_tokens, coalesce(sum(output_tokens), 0) AS output_tokens,
                   coalesce(sum(cost_usd), 0)::float AS cost_usd
            FROM request_log WHERE at >= :since AND route = '/chat'""", since=since)[0]
        timeline = _rows(session, f"""
            SELECT date_bin(make_interval(mins => :minutes), at, TIMESTAMPTZ '2000-01-01 00:00+00') AS start, {_FIGURES}
            FROM request_log WHERE at >= :since AND route = '/chat' GROUP BY 1 ORDER BY 1""",
                         since=since, minutes=minutes)
        routes = _rows(session, f"""
            SELECT method, route, {_FIGURES} FROM request_log WHERE at >= :since
            GROUP BY method, route ORDER BY requests DESC, route""", since=since)
        steps = _rows(session, """
            SELECT key AS step, count(*) AS requests,
                   round(percentile_cont(0.5) WITHIN GROUP (ORDER BY value::float)) AS median_ms,
                   round(percentile_cont(0.95) WITHIN GROUP (ORDER BY value::float)) AS p95_ms
            FROM request_log, json_each_text(steps) WHERE at >= :since AND route = '/chat'
            GROUP BY key ORDER BY p95_ms DESC, key""", since=since)
        refusals = _rows(session, """
            SELECT reason, count(*) AS requests FROM request_log
            WHERE at >= :since AND outcome = 'refused' GROUP BY reason ORDER BY requests DESC, reason""", since=since)
        errors = _rows(session, """
            SELECT route, error_type, error_step, error_at, count(*) AS requests, max(at) AS last_at FROM request_log
            WHERE at >= :since AND error_type IS NOT NULL
            GROUP BY route, error_type, error_step, error_at ORDER BY requests DESC, last_at DESC LIMIT 20""",
                       since=since)
    return {
        "hours": hours, "bucket_minutes": minutes, "questions": questions, "timeline": timeline, "routes": routes,
        "steps": steps, "refusals": refusals, "errors": errors,
        "model": settings.groq_model if settings.llm_provider == "groq" else None}


@router.get("/requests")
def requests(
    hours: Hours = 24,
    outcome: Literal["ok", "refused", "rejected", "error"] | None = None,
    request_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """List the newest requests. An ID, which a failed answer shows to the user, finds one of any age."""
    monitoring.flush()
    query = select(RequestLog).order_by(RequestLog.at.desc(), RequestLog.id.desc()).limit(limit)
    if request_id:
        query = query.where(RequestLog.request_id == str(request_id))
    else:
        query = query.where(RequestLog.at >= func.now() - timedelta(hours=hours))
    if outcome:
        query = query.where(RequestLog.outcome == outcome)
    with get_session() as session:
        return {"items": [
            {column.name: getattr(row, column.name) for column in RequestLog.__table__.columns}
            | {"cost_usd": float(row.cost_usd)}
            for row in session.scalars(query)]}
