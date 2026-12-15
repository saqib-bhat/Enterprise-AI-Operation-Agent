"""Typed contracts shared by tool routing and execution."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


class ToolRisk(str, Enum):
    READ_ONLY = "read_only"
    RETRIEVAL = "retrieval"
    COMPUTATION = "computation"


class ExecutionStatus(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    REJECTED = "rejected"


class SQLToolInput(BaseModel):
    query: str = Field(min_length=1, max_length=100000)
    model_config = ConfigDict(extra="forbid")


class RetrievalToolInput(BaseModel):
    query: str = Field(min_length=1, max_length=10000)
    model_config = ConfigDict(extra="forbid")


class CalculatorOperationInput(BaseModel):
    op: Literal[
        "percentage_change", "percentage_difference", "total", "average",
        "ratio", "growth_rate", "percentage_of",
    ]
    args: list[float | int] = Field(default_factory=list, max_length=8)
    model_config = ConfigDict(extra="forbid")


class CalculatorToolInput(BaseModel):
    operations: list[CalculatorOperationInput] = Field(default_factory=list, max_length=32)
    model_config = ConfigDict(extra="forbid")


class AnalysisParameters(BaseModel):
    operation: Literal["trend", "groupby"] = "groupby"
    source: Literal["sales", "inventory"] = "sales"
    date_column: Literal["date"] = "date"
    metric: Literal["revenue", "total_cost", "quantity"] = "revenue"
    freq: Literal["ME", "M", "D", "W", "Q"] = "ME"
    group_by: list[Literal["category", "product_id", "order_id", "vendor_id"]] = Field(default_factory=list, max_length=8)
    aggregations: dict[Literal["revenue", "total_cost", "quantity"], Literal["sum", "mean", "min", "max", "count"]] = Field(default_factory=dict, max_length=8)
    model_config = ConfigDict(extra="forbid")


class AnalysisToolInput(BaseModel):
    params: AnalysisParameters = Field(default_factory=AnalysisParameters)
    model_config = ConfigDict(extra="forbid")


class ToolOutputSchema(BaseModel):
    success: bool | None = None
    error: str | None = None
    row_count: int | None = None
    truncated: bool | None = None
    results: list[Any] | None = None
    model_config = ConfigDict(extra="allow")


class ToolDefinition(BaseModel):
    name: str
    risk: ToolRisk
    description: str
    input_schema: type[BaseModel]
    output_schema: type[BaseModel]
    model_config = ConfigDict(arbitrary_types_allowed=True)


class ToolExecutionRecord(BaseModel):
    execution_id: str
    request_id: str | None = None
    tool_name: str
    input_summary: dict[str, Any] = Field(default_factory=dict)
    status: ExecutionStatus
    started_at: datetime
    completed_at: datetime
    result_metadata: dict[str, Any] = Field(default_factory=dict)
    error: dict[str, str] | None = None
    model_config = ConfigDict(extra="forbid")


TOOL_DEFINITIONS = {
    "sql": ToolDefinition(name="sql", risk=ToolRisk.READ_ONLY, description="Read-only business data query", input_schema=SQLToolInput, output_schema=ToolOutputSchema),
    "rag": ToolDefinition(name="rag", risk=ToolRisk.RETRIEVAL, description="Retrieve approved reference documents", input_schema=RetrievalToolInput, output_schema=ToolOutputSchema),
    "calculator": ToolDefinition(name="calculator", risk=ToolRisk.COMPUTATION, description="Perform bounded numeric calculations", input_schema=CalculatorToolInput, output_schema=ToolOutputSchema),
    "data_analysis": ToolDefinition(name="data_analysis", risk=ToolRisk.READ_ONLY, description="Analyze approved business datasets", input_schema=AnalysisToolInput, output_schema=ToolOutputSchema),
}
