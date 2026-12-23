from __future__ import annotations

from functools import lru_cache
from typing import Any

from langgraph.graph import StateGraph

from app import monitoring
from app.agent.contracts import ExecutionStatus
from app.agent.query_spec import compile_sql
from app.agent.state import AgentState, AgentStateContract, make_initial_state
from app.agent import (
    planner,
    router,
    tool_executor,
    evidence,
    verifier,
    response,
)


def build_graph() -> StateGraph:
    """Build the Enterprise AI Operations LangGraph workflow.

    Workflow:

        START
          ↓
        Planner
          ↓
        Router
          ↓
      ToolExecution
          ↓
    EvidenceCollection
          ↓
       Verifier
          ↓
    ResponseGenerator
          ↓
         END
    """

    graph = StateGraph(AgentState)

    # ---------------------------------------------------------
    # Planner
    # ---------------------------------------------------------
    def node_planner(state: AgentState) -> AgentState:
        reading = planner.interpret(state.get("user_query", ""), state.get("context"))
        state["follow_up"] = reading.follow_up
        state["plan"] = planner.determine_plan(reading)
        state["calc_ops"] = reading.calc_ops
        state["notes"] = reading.notes
        state["refusal"] = reading.message
        state["refusal_reason"] = reading.reason
        if reading.spec:
            state["query_spec"] = reading.spec.model_dump(mode="json")
            state["sql_query"], state["sql_params"] = compile_sql(reading.spec)
        return state

    # ---------------------------------------------------------
    # Router
    # ---------------------------------------------------------
    def node_router(state: AgentState) -> AgentState:
        plan = state.get("plan", [])

        try:
            AgentStateContract.model_validate(state)
            selected_tools = router.route(plan)
            state["agent_steps"] = len(selected_tools)

            state["selected_tools"] = selected_tools

        except (ValueError, TypeError) as exc:
            # Invalid planner output must not crash the entire graph.
            # Store the error in state so the caller can inspect it.
            monitoring.current().record_error(exc, "plan")
            state["selected_tools"] = []
            state.setdefault("errors", []).append(str(exc))

        return state

    # ---------------------------------------------------------
    # Tool execution
    # ---------------------------------------------------------
    def node_tool_execution(state: AgentState) -> AgentState:
        selected_tools = state.get("selected_tools", [])

        if selected_tools:
            tool_executor.execute_tools(
                selected_tools,
                state,
            )

        return state

    # ---------------------------------------------------------
    # Evidence collection
    # ---------------------------------------------------------
    def node_evidence_collection(state: AgentState) -> AgentState:
        evidence.collect_evidence(state)
        return state

    # ---------------------------------------------------------
    # Verification
    # ---------------------------------------------------------
    def node_verifier(state: AgentState) -> AgentState:
        result = verifier.verify(state)
        state["verification_result"] = result

        return state

    # ---------------------------------------------------------
    # Response generation
    # ---------------------------------------------------------
    def node_response_generator(state: AgentState) -> AgentState:
        result = response.generate_response(state)
        state["verification_result"] = verifier.verify_answer(state)
        answered = bool(state.get("data_answer") or state.get("document_answer"))
        if answered and not state["verification_result"]["ok"]:
            result["Answer"] = response.INSUFFICIENT
            result["Limitations"] = "Verification failed, so no answer is given."
        state["final_response"] = result
        state["final_answer"] = result["Answer"]
        return state

    # ---------------------------------------------------------
    # Register nodes
    # ---------------------------------------------------------
    def add_step(node: str, step: str, run) -> None:
        def measured(state: AgentState) -> AgentState:
            with monitoring.step(step):
                return run(state)
        graph.add_node(node, measured)

    add_step("Planner", "understand", node_planner)

    graph.add_node(
        "Router",
        node_router,
    )

    # Each tool is measured on its own, see tool_executor.
    graph.add_node(
        "ToolExecution",
        node_tool_execution,
    )

    add_step("EvidenceCollection", "evidence", node_evidence_collection)
    add_step("Verifier", "verify", node_verifier)
    add_step("ResponseGenerator", "write_answer", node_response_generator)

    # ---------------------------------------------------------
    # Entry point
    # ---------------------------------------------------------
    graph.set_entry_point("Planner")

    # ---------------------------------------------------------
    # Planner → Router
    # ---------------------------------------------------------
    graph.add_edge(
        "Planner",
        "Router",
    )

    # ---------------------------------------------------------
    # Router → ToolExecution / EvidenceCollection
    # ---------------------------------------------------------
    def router_path(state: AgentState) -> str:
        if state.get("selected_tools"):
            return "ToolExecution"

        return "EvidenceCollection"

    graph.add_conditional_edges(
        "Router",
        router_path,
        {
            "ToolExecution": "ToolExecution",
            "EvidenceCollection": "EvidenceCollection",
        },
    )

    # ---------------------------------------------------------
    # ToolExecution → EvidenceCollection
    # ---------------------------------------------------------
    graph.add_edge(
        "ToolExecution",
        "EvidenceCollection",
    )

    # ---------------------------------------------------------
    # EvidenceCollection → Verifier
    # ---------------------------------------------------------
    graph.add_edge(
        "EvidenceCollection",
        "Verifier",
    )

    graph.add_edge(
        "Verifier",
        "ResponseGenerator",
    )

    # ---------------------------------------------------------
    # ResponseGenerator → END
    # ---------------------------------------------------------
    graph.set_finish_point("ResponseGenerator")

    return graph


@lru_cache(maxsize=1)
def _compiled_graph():
    return build_graph().compile()


def _record_outcome(state: AgentState, trace: monitoring.Trace) -> None:
    """Tell the request log how the question ended."""
    failed = [record for record in state.get("execution_records", []) if record["status"] != ExecutionStatus.SUCCEEDED]
    quoted = any(item.get("source") == "rag" for item in state.get("evidence", []))
    if failed:
        trace.outcome = "error"
        trace.reason = f"{failed[0]['tool_name']}_{failed[0]['status']}"
    elif state.get("refusal") and not quoted:
        trace.outcome, trace.reason = "refused", state.get("refusal_reason")
    elif not (state.get("verification_result") or {}).get("ok"):
        trace.outcome = "refused"
        trace.reason = "not_in_the_documents" if state.get("selected_tools") == ["rag"] else "failed_verification"
    else:
        trace.outcome = "ok"


def run_graph(query: str, context: dict[str, Any] | None = None) -> AgentState:
    """Answer a question. `context` is the query of the question before, which a follow-up may change."""

    trace = monitoring.current()
    state = make_initial_state(query, context)
    AgentStateContract.model_validate(state)

    result = _compiled_graph().invoke(state)
    AgentStateContract.model_validate(result)
    _record_outcome(result, trace)
    result["latency"] = {name: round(seconds, 4) for name, seconds in trace.steps.items()}

    return result
