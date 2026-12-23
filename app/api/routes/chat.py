"""Chat endpoint for the Enterprise AI Operations Agent API."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from app.agent.graph import run_graph
from app.agent.query_spec import QuerySpec
from app.api.access import may_chat
from app.auth.store import CurrentUser
from app.monitoring import current, step
from app.orders import chat as stock_chat

router = APIRouter()


class ChatRequest(BaseModel):
    """Request model for chat endpoint."""
    query: str = Field(..., min_length=1, max_length=10000, description="User query")

    context: QuerySpec | None = Field(default=None, description="The context of the last answer, for a follow-up")

    @field_validator("query")
    @classmethod
    def validate_query_not_empty(cls, v: str) -> str:
        """Validate that query is not empty or whitespace-only."""
        if not v or not v.strip():
            raise ValueError("Query cannot be empty or whitespace-only")
        return v


class ChatResponse(BaseModel):
    """Response model for chat endpoint."""
    query: str
    answer: str
    tools_used: list[str]
    evidence: list[dict]
    verification: dict
    errors: list[str]
    latency: dict[str, float]
    # Purchase orders that this message drafted.
    order_ids: list[int] = []
    # Send this back with the next question, so that it can be a follow-up.
    context: dict | None = None


class ErrorResponse(BaseModel):
    """Error response model."""
    detail: str


@router.post(
    "/chat",
    response_model=ChatResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid query"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    },
)
def chat(request: ChatRequest, user: Annotated[CurrentUser, Depends(may_chat)]):
    """Process a user query through the LangGraph agent.
    
    Args:
        request: ChatRequest containing the user's query
        
    Returns:
        ChatResponse with the agent's answer and metadata
        
    An error is recorded and turned into a reply with status 500 by the middleware in app/api/main.py.
    """
    stock_request = stock_chat.read(request.query)
    if stock_request:
        with step("stock"):
            reply = stock_chat.answer(stock_request, user)
        if not reply["verification"]["ok"]:
            current().outcome, current().reason = "refused", "unknown_warehouse"
        return ChatResponse(query=request.query, **reply)

    state = run_graph(request.query, request.context.model_dump(mode="json") if request.context else None)
    return ChatResponse(
        query=state.get("user_query", request.query),
        answer=(state.get("final_response") or {}).get(
            "Answer",
            "Unable to generate a verified answer from the available evidence.",
        ),
        tools_used=state.get("selected_tools", []),
        evidence=state.get("evidence", []),
        verification=state.get("verification_result", {}),
        errors=state.get("errors", []),
        latency=state.get("latency", {}),
        context=state.get("query_spec") if state.get("verification_result", {}).get("ok") else None,
    )
