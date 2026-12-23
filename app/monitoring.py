"""Keep one row per request: how long each step took, how it ended, and what the model cost.

A row never holds the question, the answer or the text of an error, because each of them can repeat what a person
typed. An error is described by its type and the line of code it came from.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Iterator, Literal

from sqlalchemy import delete, insert

from app.auth.limits import consume
from app.config import settings
from app.database.connection import get_session
from app.database.models import ModelReply, RequestLog

logger = logging.getLogger(__name__)

KEEP_DAYS = 30
_ROOT = Path(__file__).resolve().parents[1]

Outcome = Literal["ok", "refused", "rejected", "error"]


@dataclass
class Trace:
    """What is known about one request while it runs."""
    steps: dict[str, float] = field(default_factory=dict)
    outcome: Outcome | None = None
    reason: str | None = None
    role: str | None = None
    error_type: str | None = None
    error_step: str | None = None
    error_at: str | None = None
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    _last_error: BaseException | None = None

    def record_error(self, error: BaseException, step: str | None = None) -> None:
        if self._last_error is error:
            # The same error on its way up. The innermost step is the useful one.
            return
        self._last_error = error
        # PostgreSQL and the model provider both give short codes that say more than the type.
        original = getattr(error, "orig", None)
        detail = getattr(original, "sqlstate", None) if original else getattr(error, "code", None)
        name = f"{type(error).__name__} {detail}" if detail else type(error).__name__
        # An earlier error is often the cause of a later one.
        self.error_type = (f"{name} after {self.error_type}" if self.error_type else name)[:100]
        self.error_step = step
        self.error_at = _place(error)


def _place(error: BaseException) -> str | None:
    """Return the last line of this project's own code that the error passed through."""
    place, frame = None, error.__traceback__
    while frame:
        path = Path(frame.tb_frame.f_code.co_filename)
        if path.is_relative_to(_ROOT / "app"):
            place = f"{path.relative_to(_ROOT).as_posix()}:{frame.tb_lineno} {frame.tb_frame.f_code.co_name}"
        frame = frame.tb_next
    return place


_trace: ContextVar[Trace | None] = ContextVar("trace", default=None)


def start_trace() -> Trace:
    trace = Trace()
    _trace.set(trace)
    return trace


def current() -> Trace:
    """Return the trace of this request. Scripts and the order worker have none, so they get a new one."""
    return _trace.get() or start_trace()


@contextmanager
def step(name: str) -> Iterator[None]:
    """Measure a step in seconds, and remember it if it fails."""
    trace, started = current(), time.monotonic()
    try:
        yield
    except Exception as error:
        trace.record_error(error, name)
        raise
    finally:
        trace.steps[name] = trace.steps.get(name, 0.0) + time.monotonic() - started


# ---------- storage ----------

# Rows wait here for the writer, so no request waits for them. They also survive a short database outage.
_waiting: deque[dict] = deque(maxlen=5000)
_writing = Lock()


def save(trace: Trace, request_id: str, method: str, route: str, status: int, seconds: float) -> None:
    """Queue the row of a finished request."""
    outcome = "error" if status >= 500 else "rejected" if status >= 400 else trace.outcome or "ok"
    cost = (trace.input_tokens * settings.model_input_price
            + trace.output_tokens * settings.model_output_price) / 1_000_000
    _waiting.append({
        "request_id": request_id, "at": datetime.now(timezone.utc), "method": method, "route": route,
        "status": status, "role": trace.role, "outcome": outcome, "reason": trace.reason,
        "error_type": trace.error_type, "error_step": trace.error_step, "error_at": trace.error_at,
        "duration_ms": round(seconds * 1000, 1),
        "steps": {name: round(value * 1000, 1) for name, value in trace.steps.items()},
        "model_calls": trace.model_calls, "input_tokens": trace.input_tokens, "output_tokens": trace.output_tokens,
        "cost_usd": Decimal(str(round(cost, 8)))})


def flush() -> None:
    """Write the waiting rows. If that fails they stay in the queue."""
    with _writing:
        rows = [_waiting.popleft() for _ in range(len(_waiting))]
        if not rows:
            return
        try:
            with get_session() as session, session.begin():
                session.execute(insert(RequestLog), rows)
        except Exception:
            _waiting.extendleft(reversed(rows))
            raise


def _run(stop: Event) -> None:
    while not stop.is_set():
        stop.wait(1)
        try:
            flush()
            if consume("request-log-cleanup", 1, 86_400):
                with get_session() as session, session.begin():
                    session.execute(delete(RequestLog).where(
                        RequestLog.at < datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)))
                    session.execute(delete(ModelReply).where(
                        ModelReply.created_at < datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)))
        except Exception as error:
            logger.error("request_log_failed category=%s waiting=%d", type(error).__name__, len(_waiting))
            stop.wait(10)


def start() -> Event:
    """Write rows in the background. Set the returned event to write the rest and stop."""
    stop = Event()
    Thread(target=_run, args=(stop,), name="request-log", daemon=True).start()
    return stop
