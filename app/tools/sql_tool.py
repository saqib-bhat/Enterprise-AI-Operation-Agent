from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any, Dict, Sequence

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.config import settings
from app.database.connection import get_readonly_engine
from app.monitoring import current

logger = logging.getLogger(__name__)

# https://www.postgresql.org/docs/current/errcodes-appendix.html
_ERRORS = {
    "57014": "Query execution timed out",
    "42501": "SQL operation is not permitted",
    "25006": "SQL operation is not permitted",
}
# Both settings end with the transaction. PostgreSQL refuses to turn read-only off once a query has run.
_LIMITS = text(
    "SELECT set_config('transaction_read_only', 'on', true), set_config('statement_timeout', :timeout, true)")


def _plain(value: Any) -> Any:
    """Turn database types into the numbers and text that the rest of the agent and JSON use."""
    if isinstance(value, Decimal):
        return float(value)
    return value.isoformat() if isinstance(value, date) else value


def execute_select(query: str, params: Sequence[Any] = ()) -> Dict[str, Any]:
    """Execute one bounded query as the database role that can only read the business tables."""
    if not isinstance(query, str) or not query.strip():
        return {"success": False, "error": "Query must be a non-empty string"}
    try:
        with get_readonly_engine().connect() as connection:
            connection.execute(_LIMITS, {"timeout": str(settings.sql_execution_timeout_ms)})
            result = connection.exec_driver_sql(query, tuple(params))
            columns = list(result.keys())
            rows = result.fetchmany(settings.sql_max_rows + 1)
    except DBAPIError as exc:
        code = getattr(exc.orig, "sqlstate", None)
        current().record_error(exc, "sql")
        logger.warning("sql_failed sqlstate=%s", code)
        if "multiple commands" in str(exc.orig):
            error = "Multiple statements are not allowed"
        else:
            error = _ERRORS.get(code or "", "Query could not be executed")
        return {"success": False, "error": error}
    except SQLAlchemyError as exc:
        current().record_error(exc, "sql")
        return {"success": False, "error": "Query could not be executed"}
    except Exception as exc:
        current().record_error(exc, "sql")
        return {"success": False, "error": "Database query failed"}
    truncated = len(rows) > settings.sql_max_rows
    plain = [tuple(_plain(value) for value in row) for row in rows[:settings.sql_max_rows]]
    return {"success": True, "columns": columns, "rows": plain, "row_count": len(plain), "truncated": truncated}
