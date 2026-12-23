from typing import TypedDict, List, Dict, Any, Optional
import uuid
from pydantic import BaseModel, Field


class AgentState(TypedDict, total=False):
    run_id: str
    agent_steps: int
    execution_records: List[Dict[str, Any]]
    user_query: str
    # The query of the question before, for a follow-up such as "and for Europe?".
    context: Optional[Dict[str, Any]]
    follow_up: bool

    # Planning and routing
    plan: List[str]
    selected_tools: List[str]

    # Tool execution
    tool_results: Dict[str, Any]
    query_spec: Optional[Dict[str, Any]]
    sql_query: Optional[str]
    sql_params: List[Any]
    sql_results: Any
    calc_ops: List[Dict[str, Any]]
    calculations: Dict[str, Any]
    retrieved_documents: List[Dict[str, Any]]

    # Evidence and verification
    evidence: List[Dict[str, Any]]
    verification_result: Dict[str, Any]

    # Final response
    notes: List[str]
    refusal: Optional[str]
    refusal_reason: Optional[str]
    data_answer: Optional[str]
    document_answer: Optional[str]
    document_summary: Optional[str]
    final_answer: Optional[str]
    final_response: Optional[Dict[str, Any]]

    # Operational information
    errors: List[str]
    latency: Dict[str, float]


class AgentStateContract(BaseModel):
    """Validate the orchestration envelope while leaving tool payloads flexible."""
    run_id: str
    agent_steps: int = Field(ge=0)
    user_query: str = Field(min_length=1, max_length=10000)
    plan: List[str] = Field(default_factory=list)
    selected_tools: List[str] = Field(default_factory=list)
    execution_records: List[Dict[str, Any]] = Field(default_factory=list)


def make_initial_state(query: str, context: Optional[Dict[str, Any]] = None) -> AgentState:
    return AgentState(
        run_id=str(uuid.uuid4()),
        agent_steps=0,
        execution_records=[],
        user_query=query,
        context=context,
        follow_up=False,
        plan=[],
        selected_tools=[],

        # Tool state
        tool_results={},
        query_spec=None,
        sql_query=None,
        sql_params=[],
        sql_results=None,
        calc_ops=[],
        calculations={},
        retrieved_documents=[],

        # Verification
        evidence=[],
        verification_result={},

        # Response
        notes=[],
        refusal=None,
        refusal_reason=None,
        data_answer=None,
        document_answer=None,
        document_summary=None,
        final_answer=None,
        final_response=None,

        # Operational state
        errors=[],
        latency={},
    )
