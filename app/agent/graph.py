from __future__ import annotations


from langgraph.graph import StateGraph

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
        reading = planner.interpret(state.get("user_query", ""))
        state["plan"] = planner.determine_plan(reading)
        state["calc_ops"] = reading.calc_ops
        state["notes"] = reading.notes
        state["refusal"] = reading.message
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
    graph.add_node(
        "Planner",
        node_planner,
    )

    graph.add_node(
        "Router",
        node_router,
    )

    graph.add_node(
        "ToolExecution",
        node_tool_execution,
    )

    graph.add_node(
        "EvidenceCollection",
        node_evidence_collection,
    )

    graph.add_node(
        "Verifier",
        node_verifier,
    )

    graph.add_node(
        "ResponseGenerator",
        node_response_generator,
    )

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


def run_graph(query: str) -> AgentState:
    """Run the compiled LangGraph agent for a user query."""

    state = make_initial_state(query)
    AgentStateContract.model_validate(state)

    graph = build_graph()
    compiled_graph = graph.compile()

    result = compiled_graph.invoke(state)
    AgentStateContract.model_validate(result)

    return result
