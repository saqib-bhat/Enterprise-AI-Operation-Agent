from app.agent import router, tool_executor
from app.config import settings
from app.agent.contracts import ExecutionStatus, TOOL_DEFINITIONS, ToolRisk


def test_unknown_planner_tools_are_rejected():
    try:
        router.route(["shell"])
        assert False, "unknown tools must be rejected"
    except ValueError:
        pass


def test_invalid_planner_shape_is_handled():
    try:
        router.route("sql")
        assert False, "non-list plans must be rejected"
    except ValueError:
        pass


def test_tool_execution_records_safe_metadata():
    state = {"sql_query": "SELECT 1", "tool_results": {}}
    result = tool_executor.execute_tools(["sql"], state)
    assert "sql" in result
    record = state["execution_records"][0]
    assert record["tool_name"] == "sql"
    assert record["status"] == ExecutionStatus.SUCCEEDED.value
    assert record["input_summary"]["query_length"] == len("SELECT 1")
    assert "SELECT 1" not in str(record)
    assert record["execution_id"]
    assert record["started_at"] and record["completed_at"]


def test_unknown_execution_is_recorded_as_rejected():
    state = {}
    result = tool_executor.execute_tools(["shell"], state)
    assert result["shell"]["success"] is False
    assert state["execution_records"][0]["status"] == ExecutionStatus.REJECTED.value


def test_invalid_tool_input_is_rejected_with_safe_record():
    state = {"sql_query": None}
    result = tool_executor.execute_tools(["sql"], state)
    assert result["sql"]["success"] is False
    record = state["execution_records"][0]
    assert record["status"] == ExecutionStatus.REJECTED.value
    assert record["error"]["code"] == "invalid_tool_input"


def test_calculator_operation_schema_rejects_unregistered_operation():
    state = {"calc_ops": [{"op": "shell", "args": []}]}
    result = tool_executor.execute_tools(["calculator"], state)
    assert result["calculator"]["success"] is False
    assert state["execution_records"][0]["status"] == ExecutionStatus.REJECTED.value


def test_execution_record_correlates_with_request_id():
    from app.observability import request_id_var
    request_id = "12345678-1234-5678-1234-567812345678"
    token = request_id_var.set(request_id)
    try:
        state = {"sql_query": "SELECT 1"}
        tool_executor.execute_tools(["sql"], state)
        assert state["execution_records"][0]["request_id"] == request_id
    finally:
        request_id_var.reset(token)


def test_tool_exception_is_recorded_without_internal_details(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("sensitive internal detail")

    monkeypatch.setattr(tool_executor.sql_tool, "execute_select", fail)
    state = {"sql_query": "SELECT 1"}
    result = tool_executor.execute_tools(["sql"], state)
    assert result["sql"]["error"] == "Tool execution failed"
    assert state["execution_records"][0]["status"] == ExecutionStatus.FAILED.value
    assert "sensitive internal detail" not in str(state["execution_records"])


def test_tool_wait_timeout_is_recorded(monkeypatch):
    import time

    def slow(*args, **kwargs):
        time.sleep(0.05)
        args[1]["late_mutation"] = True
        args[1]["tool_results"]["shared"]["late"] = True
        return {"sql": {"success": True}}

    monkeypatch.setattr(tool_executor, "_execute_tools_unbounded", slow)
    monkeypatch.setattr(settings, "tool_execution_timeout", 0.001)
    state = {"sql_query": "SELECT 1", "tool_results": {"shared": {"value": 1}}}
    result = tool_executor.execute_tools(["sql"], state)
    assert result["sql"]["error"] == "Tool execution timed out"
    assert state["execution_records"][0]["status"] == ExecutionStatus.TIMED_OUT.value
    time.sleep(0.06)
    assert "late_mutation" not in state
    assert state["tool_results"]["shared"] == {"value": 1}


def test_late_worker_exception_is_not_exposed_or_applied(monkeypatch, caplog):
    import time

    def slow_failure(*args, **kwargs):
        time.sleep(0.05)
        args[1]["late_mutation"] = True
        raise RuntimeError("secret late worker failure")

    monkeypatch.setattr(tool_executor, "_execute_tools_unbounded", slow_failure)
    monkeypatch.setattr(settings, "tool_execution_timeout", 0.001)
    state = {"sql_query": "SELECT 1"}
    result = tool_executor.execute_tools(["sql"], state)
    time.sleep(0.06)
    assert result["sql"]["error"] == "Tool execution timed out"
    assert "late_mutation" not in state
    assert "secret late worker failure" not in caplog.text
    assert state["execution_records"][0]["status"] == ExecutionStatus.TIMED_OUT.value


def test_registered_tools_have_no_external_write_risk():
    assert TOOL_DEFINITIONS
    assert all(
        definition.risk in {ToolRisk.READ_ONLY, ToolRisk.RETRIEVAL, ToolRisk.COMPUTATION}
        for definition in TOOL_DEFINITIONS.values()
    )
