from __future__ import annotations

from typing import Dict, Any, List
import uuid
import logging
import contextvars
import copy
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

from app.tools import (
    sql_tool,
    calculator_tool,
    data_analysis_tool,
)
from app.agent.contracts import ExecutionStatus, TOOL_DEFINITIONS, ToolExecutionRecord
from app.agent.query_spec import METRICS, QuerySpec
from app.agent.summary import group_name
from app.config import settings
from app.monitoring import current, step
from app.observability import request_id_var

logger = logging.getLogger(__name__)

try:
    from app.rag import retrieval as rag_tool
except Exception:
    rag_tool = None  # type: ignore[assignment]


def _comparison_operations(spec: Any, sql_results: Any) -> List[Dict[str, Any]]:
    """Turn the rows of two compared periods into percentage-change calculations."""
    if not spec or not isinstance(sql_results, dict) or not sql_results.get("success"):
        return []
    query = QuerySpec.model_validate(spec)
    rows = [dict(zip(sql_results["columns"], row)) for row in sql_results["rows"]]
    by_key = {(row.get("period"), *(row[name] for name in query.group_by)): row for row in rows}
    groups = list(dict.fromkeys(key[1:] for key in by_key))
    operations = []
    for first, second in query.pairs:
        before, after = query.periods[first].label, query.periods[second].label
        for group in groups:
            old, new = by_key.get((before, *group), {}), by_key.get((after, *group), {})
            for metric in query.metrics:
                if old.get(metric) and new.get(metric) is not None:
                    label = [f"{before} to {after}", *map(str, group)]
                    if len(query.metrics) > 1:
                        label.append(METRICS[metric].label)
                    operations.append({
                        "op": "percentage_change", "args": [old[metric], new[metric]],
                        "label": ", ".join(label), "metric": metric,
                        "before": before, "after": after,
                        "group": ", ".join(group_name(*pair) for pair in zip(query.group_by, group)),
                    })
    return operations


def _execute_tools_unbounded(
    tools: List[str],
    state: Dict[str, Any],
) -> Dict[str, Any]:
    """Execute the selected tools using the current agent state.

    SQL executes before calculator so calculator operations can consume
    SQL results.
    """

    results: Dict[str, Any] = {}

    for tool in tools:

        # ---------------------------------------------------------
        # SQL
        # ---------------------------------------------------------
        if tool == "sql":
            query = state.get("sql_query")

            if not query:
                result = {
                    "success": False,
                    "error": "No SQL query was generated",
                }
            else:
                result = sql_tool.execute_select(
                    query,
                    state.get("sql_params") or (),
                )

            results["sql"] = result
            state["sql_results"] = result

        # ---------------------------------------------------------
        # RAG
        # ---------------------------------------------------------
        elif tool == "rag":

            if rag_tool is None:
                result = {
                    "success": False,
                    "error": "RAG tool not available",
                }
            else:
                result = rag_tool.retrieve(
                    state.get("user_query", "")
                )

            results["rag"] = result

            if (
                isinstance(result, dict)
                and result.get("results")
            ):
                state.setdefault(
                    "retrieved_documents",
                    [],
                ).extend(
                    result.get("results")
                )
            else:
                state.setdefault(
                    "retrieved_documents",
                    [],
                ).append(result)

        # ---------------------------------------------------------
        # Calculator
        # ---------------------------------------------------------
        elif tool == "calculator":

            operations = state.get("calc_ops") or _comparison_operations(
                state.get("query_spec"), state.get("sql_results"))
            state["calc_ops"] = operations

            calculator_results: Dict[str, Any] = {}

            for operation in operations:
                name = operation.get("op")
                args = operation.get("args", [])
                label = str(operation.get("label") or name)

                try:
                    if name == "percentage_change":
                        calculator_results[label] = (
                            calculator_tool.percentage_change(
                                *args
                            )
                        )

                    elif name == "percentage_difference":
                        calculator_results[label] = (
                            calculator_tool.percentage_difference(
                                *args
                            )
                        )

                    elif name == "total":
                        calculator_results[label] = (
                            calculator_tool.total(
                                args
                            )
                        )

                    elif name == "average":
                        calculator_results[label] = (
                            calculator_tool.average(
                                args
                            )
                        )

                    elif name == "ratio":
                        calculator_results[label] = (
                            calculator_tool.ratio(
                                *args
                            )
                        )

                    elif name == "growth_rate":
                        calculator_results[label] = (
                            calculator_tool.growth_rate(
                                *args
                            )
                        )
                    elif name == "percentage_of":
                        calculator_results[label] = (
                            calculator_tool.percentage_of(
                                *args
                            )
                        )

                    else:
                        calculator_results[label] = {
                            "success": False,
                            "error": (
                                f"Unsupported calculator operation: "
                                f"{name}"
                            ),
                        }

                except Exception as exc:
                    calculator_results[label] = {
                        "success": False,
                        "error": str(exc),
                    }

            results["calculator"] = calculator_results
            state["calculations"] = calculator_results

        # ---------------------------------------------------------
        # Data Analysis
        # ---------------------------------------------------------
        elif tool == "data_analysis":

            result = data_analysis_tool.trend(QuerySpec.model_validate(state.get("query_spec")))

            results["data_analysis"] = result

            state.setdefault(
                "tool_results",
                {},
            )["data_analysis"] = result

        # ---------------------------------------------------------
        # Unknown tool
        # ---------------------------------------------------------
        else:
            results[tool] = {
                "success": False,
                "error": "Unknown tool",
            }

    state.setdefault(
        "tool_results",
        {}
    ).update(results)

    return results


_tool_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-tool")


def execute_tools(tools: List[str], state: Dict[str, Any]) -> Dict[str, Any]:
    """Execute approved tools with bounded waiting and privacy-safe records."""
    results: Dict[str, Any] = {}
    for tool in tools:
        execution_id = str(uuid.uuid4())
        started = datetime.now(timezone.utc)
        status = ExecutionStatus.SUCCEEDED
        error = None
        if tool not in TOOL_DEFINITIONS:
            status = ExecutionStatus.REJECTED
            error = {"code": "unknown_tool", "message": "Tool is not registered"}
            results[tool] = {"success": False, "error": error["message"]}
        else:
            definition = TOOL_DEFINITIONS[tool]
            raw_input = {
                "sql": {"query": state.get("sql_query")},
                "rag": {"query": state.get("user_query", "")},
                "calculator": {"operations": state.get("calc_ops", [])},
                "data_analysis": {"spec": state.get("query_spec")},
            }[tool]
            try:
                definition.input_schema.model_validate(raw_input)
            except Exception:
                status = ExecutionStatus.REJECTED
                error = {"code": "invalid_tool_input", "message": "Tool input is invalid"}
                results[tool] = {"success": False, "error": error["message"]}
                state.setdefault("tool_results", {})[tool] = results[tool]
            if status != ExecutionStatus.REJECTED:
                worker_state = copy.deepcopy(state)
                # The copied context gives the thread the request's ID and trace.
                future = _tool_pool.submit(
                    contextvars.copy_context().run, _execute_tools_unbounded, [tool], worker_state)
                try:
                    with step(tool):
                        output = future.result(timeout=settings.tool_execution_timeout)
                    state.update(worker_state)
                    results.update(output)
                    if isinstance(output.get(tool), dict) and output[tool].get("success") is False:
                        status = ExecutionStatus.FAILED
                    definition.output_schema.model_validate(output.get(tool, {}))
                except FutureTimeout:
                    future.cancel()
                    status = ExecutionStatus.TIMED_OUT
                    error = {"code": "tool_timeout", "message": "Tool execution timed out"}
                    results[tool] = {"success": False, "error": error["message"]}
                    state.setdefault("tool_results", {})[tool] = results[tool]
                    if tool == "sql":
                        state["sql_results"] = results[tool]
                except Exception as exc:
                    current().record_error(exc, tool)
                    status = ExecutionStatus.FAILED
                    error = {"code": "tool_execution_failed", "message": "Tool execution failed"}
                    results[tool] = {"success": False, "error": error["message"]}
                    state.setdefault("tool_results", {})[tool] = results[tool]

        raw_result = results.get(tool)
        metadata = {}
        if isinstance(raw_result, dict):
            metadata = {
                "success": raw_result.get("success"),
                "row_count": raw_result.get("row_count"),
                "result_count": len(raw_result.get("results", [])) if isinstance(raw_result.get("results"), list) else None,
            }
        query = state.get("sql_query") if tool == "sql" else (
            state.get("user_query") if tool == "rag" else None
        )
        summary: Dict[str, Any] = {"input_fields": [], "query_length": len(query) if isinstance(query, str) else None}
        if tool in {"sql", "rag"}:
            summary["input_fields"] = ["query"]
        elif tool == "calculator":
            operations = state.get("calc_ops", [])
            summary.update({
                "input_fields": ["operations"],
                "operation_count": len(operations) if isinstance(operations, list) else 0,
                "operation_names": [item.get("op") for item in operations[:32]
                                    if isinstance(item, dict)],
            })
        else:
            summary["input_fields"] = ["spec"]
        record = ToolExecutionRecord(
            execution_id=execution_id,
            request_id=None if request_id_var.get() == "-" else request_id_var.get(),
            tool_name=tool,
            input_summary=summary,
            status=status,
            started_at=started,
            completed_at=datetime.now(timezone.utc),
            result_metadata=metadata,
            error=error,
        )
        state.setdefault("execution_records", []).append(record.model_dump(mode="json"))
        logger.info("tool_execution_completed execution_id=%s tool=%s status=%s",
                    execution_id, tool, status.value)
    return results
