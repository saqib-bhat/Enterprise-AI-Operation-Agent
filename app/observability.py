"""Privacy-safe request correlation and structured application logging."""
from __future__ import annotations

import json
import logging
import time
import uuid
from contextvars import ContextVar

from app.config import settings

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


class SafeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        return json.dumps(payload, ensure_ascii=False)


class TextSafeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return (f"{self.formatTime(record)} {record.levelname} {record.name} "
                f"request_id={request_id_var.get()} {record.getMessage()}")


def configure_logging() -> None:
    root = logging.getLogger()
    root.setLevel(settings.log_level)
    if not any(getattr(handler, "_enterprise_safe", False) for handler in root.handlers):
        handler = logging.StreamHandler()
        handler._enterprise_safe = True  # type: ignore[attr-defined]
        handler.setFormatter(SafeFormatter() if settings.log_format == "json" else TextSafeFormatter())
        root.addHandler(handler)


def new_request_id(candidate: str | None = None) -> str:
    # Accept only UUID-shaped caller IDs to avoid log injection.
    if candidate:
        try:
            return str(uuid.UUID(candidate))
        except (ValueError, AttributeError):
            pass
    return str(uuid.uuid4())
