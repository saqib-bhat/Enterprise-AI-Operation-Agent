from __future__ import annotations

from typing import Any, Dict

from app.agent.query_spec import TIME_DIMENSIONS, QuerySpec, compile_sql
from app.tools import sql_tool


def _period_before(label: str) -> str:
    """Return the label of the month, quarter or year before this one."""
    if "-Q" in label:
        year, quarter = label.split("-Q")
        return f"{int(year) - 1}-Q4" if quarter == "1" else f"{year}-Q{int(quarter) - 1}"
    if "-" in label:
        year, month = label.split("-")
        return f"{int(year) - 1}-12" if month == "01" else f"{year}-{int(month) - 1:02d}"
    return str(int(label) - 1)


def trend(spec: QuerySpec) -> Dict[str, Any]:
    """Return a figure over time from the database, with the change from each period to the next."""
    time = next((name for name in spec.group_by if name in TIME_DIMENSIONS), None)
    if time is None:
        return {"success": False, "error": "A trend needs a month, quarter or year"}
    query, params = compile_sql(spec)
    result = sql_tool.execute_select(query, None, params)
    if not result.get("success"):
        return result
    if result.get("truncated"):
        return {"success": False, "error": "The trend has too many rows. Narrow the question."}

    rows = [dict(zip(result["columns"], row)) for row in result["rows"]]
    metric = spec.metrics[0]

    def key(row: Dict[str, Any], label: str) -> tuple:
        return (label, *(row[name] for name in spec.group_by if name != time))

    values = {key(row, row[time]): row[metric] for row in rows}
    data = []
    for row in rows:
        before = values.get(key(row, _period_before(row[time])))
        data.append({
            **row, "percent_change": round((row[metric] - before) / abs(before) * 100, 2) if before else None,
        })
    return {"success": True, "data": data, "row_count": len(data)}
