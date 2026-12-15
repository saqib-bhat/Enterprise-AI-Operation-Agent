
from __future__ import annotations

from typing import List

from app.llm.factory import get_provider
from app.llm.providers import MockProvider


def determine_plan(user_query: str) -> List[str]:
    """Determine which tools are required for the user query.

    Future/prediction questions are rejected because the current agent
    does not have a forecasting model.

    Trend-analysis requests use data_analysis alone, as required by the
    current routing contract. Other structured business-data questions
    can use SQL when retrieval or aggregation is required.
    """

    provider = get_provider()
    q = user_query.lower()

    # ---------------------------------------------------------
    # Future / prediction questions
    # ---------------------------------------------------------
    has_future_intent = any(
        phrase in q
        for phrase in (
            "next year",
            "next month",
            "next quarter",
            "future",
            "forecast",
            "predict",
            "prediction",
            "will be",
            "expected revenue",
            "expected sales",
        )
    )

    if has_future_intent:
        return []

    # ---------------------------------------------------------
    # Shared intent detection
    # ---------------------------------------------------------
    policy_words = (
        "policy",
        "sop",
        "procedure",
        "rule",
        "ceo",
        "chief executive",
        "leadership",
        "executive",
        "management",
        "company information",
        "company background",
        "minimum stock",
        "reorder",
        "approval",
        "emergency restock",
        "receiving",
        "inspection",
        "reconciliation",
        "vendor evaluation",
        "vendor contract",
        "procurement",
    )

    rag_words = (
        "policy",
        "sop",
        "procedure",
        "rule",
        "process",
        "evaluation",
        "violate",
        "violation",
        "why",
        "explain",
        "reason",
        "document",
        "ceo",
        "chief executive",
        "leadership",
        "executive",
        "management",
        "company information",
        "company background",
        "minimum stock",
        "reorder",
        "approval",
        "emergency restock",
        "receiving",
        "inspection",
        "reconciliation",
        "vendor evaluation",
        "vendor contract",
        "procurement",
    )

    data_words = (
        "revenue",
        "sales",
        "sale",
        "cost",
        "vendor",
        "inventory",
        "profit",
        "expense",
    )

    analysis_words = (
        "trend",
        "analysis",
        "analyze",
        "analyse",
        "breakdown",
        "group by",
        "segment",
        "over time",
        "monthly",
        "by month",
        "month-by-month",
    )

    calculation_words = (
        "percentage",
        "percent",
        "calculate",
        "calculation",
        "divide",
        "divided",
        "multiplied",
        "multiply",
        "times",
        "ratio",
        "average",
        "difference",
        "subtract",
        "add",
        "sum",
    )

    has_policy_words = any(word in q for word in policy_words)
    has_rag_intent = any(word in q for word in rag_words)
    has_data_words = any(word in q for word in data_words)
    has_analysis_intent = any(word in q for word in analysis_words)

    has_calculation_words = (
        any(word in q for word in calculation_words)
        or any(symbol in q for symbol in ("%", "*", "/", "+", "-"))
    )

    has_company_info_intent = any(
        phrase in q
        for phrase in (
            "ceo",
            "chief executive",
            "leadership",
            "executive",
            "management",
            "company information",
            "company background",
        )
    )

    has_sql_aggregate = any(
        word in q
        for word in (
            "average",
            "avg",
            "mean",
            "total",
            "sum",
            "count",
            "minimum",
            "maximum",
            "min",
            "max",
        )
    )

    # Trend analysis follows the existing test and routing contract:
    # the data_analysis tool is selected without adding SQL.
    has_business_trend_intent = (
        "trend" in q
        and has_analysis_intent
        and has_data_words
    )

    # ---------------------------------------------------------
    # MockProvider mode
    # ---------------------------------------------------------
    if isinstance(provider, MockProvider):
        plan: List[str] = []

        # Policy-only questions should use documents, not SQL.
        policy_only_question = (
            has_policy_words
            and not any(
                word in q
                for word in (
                    "revenue",
                    "sales",
                    "sale",
                    "cost",
                    "profit",
                    "expense",
                )
            )
        )

        # Structured business-data questions use SQL, except for
        # business trend analysis, which uses data_analysis alone.
        if (
            has_data_words
            and not policy_only_question
            and not has_business_trend_intent
        ):
            plan.append("sql")

        # Inventory summaries and other inventory data questions
        # still require SQL unless they are policy-only or trend analysis.
        if (
            "inventory" in q
            and not policy_only_question
            and not has_business_trend_intent
            and "sql" not in plan
        ):
            plan.append("sql")

        # Policy and document questions use RAG.
        if has_rag_intent:
            plan.append("rag")

        # Analysis requests use data_analysis.
        if has_analysis_intent:
            plan.append("data_analysis")

        # Calculator is reserved for mathematical operations that cannot
        # be satisfied by a standard SQL aggregate alone.
        if has_calculation_words and not has_sql_aggregate:
            if (
                has_data_words
                and not has_business_trend_intent
                and "sql" not in plan
            ):
                plan.append("sql")

            plan.append("calculator")

        # Remove duplicates while preserving order.
        seen = set()
        return [
            tool
            for tool in plan
            if not (tool in seen or seen.add(tool))
        ]

    # ---------------------------------------------------------
    # Production / LLM mode
    # ---------------------------------------------------------
    prompt = (
        f"Produce a comma-separated list of tools to answer: "
        f"{user_query}. "
        "Allowed: sql, rag, calculator, data_analysis. "
        "Rules: "
        "Use sql for structured business data retrieval and aggregation. "
        "Use rag for policies, SOPs, procedures, rules, and documents. "
        "Use data_analysis for trends, breakdowns, and analysis of data. "
        "For a request specifically asking for trend analysis, select "
        "data_analysis without SQL unless the user explicitly requests "
        "a data table, raw records, or a separate SQL aggregation. "
        "Use calculator only when an actual mathematical calculation "
        "or derived numerical result is required. "
        "Use multiple tools only when each tool performs a necessary task. "
        "Respond with tools only."
    )

    response = provider.generate(prompt)
    response_text = (response or {}).get("text", "")

    tools = [
        tool.strip().lower()
        for tool in response_text.split(",")
        if tool.strip()
    ]

    allowed = {
        "sql",
        "rag",
        "calculator",
        "data_analysis",
    }

    tools = [tool for tool in tools if tool in allowed]

    # ---------------------------------------------------------
    # Company/document questions must not use SQL.
    # ---------------------------------------------------------
    if has_company_info_intent:
        tools = [
            tool
            for tool in tools
            if tool not in {"sql", "calculator", "data_analysis"}
        ]

        if "rag" not in tools:
            tools.append("rag")

    # ---------------------------------------------------------
    # Policy/document routing
    # ---------------------------------------------------------
    policy_only_question = (
        has_policy_words
        and not any(
            word in q
            for word in (
                "revenue",
                "sales",
                "sale",
                "cost",
                "profit",
                "expense",
            )
        )
    )

    if policy_only_question:
        tools = [
            tool
            for tool in tools
            if tool not in {"sql", "calculator"}
        ]

        if "rag" not in tools:
            tools.append("rag")

    # RAG should only be used when the query has document/policy intent.
    if not has_rag_intent:
        tools = [tool for tool in tools if tool != "rag"]

    # ---------------------------------------------------------
    # Data analysis routing
    # ---------------------------------------------------------
    if has_analysis_intent:
        if "data_analysis" not in tools:
            tools.append("data_analysis")
    else:
        tools = [
            tool
            for tool in tools
            if tool != "data_analysis"
        ]

    # Trend analysis should use data_analysis alone, unless the user
    # explicitly asks for SQL output or raw/structured records.
    explicitly_requests_sql_data = any(
        phrase in q
        for phrase in (
            "sql query",
            "raw records",
            "raw data",
            "show the table",
            "data table",
            "transaction records",
        )
    )

    if has_business_trend_intent and not explicitly_requests_sql_data:
        tools = [
            tool
            for tool in tools
            if tool != "sql"
        ]

    # An analysis question with no business-data intent does not need SQL
    # merely because the model proposed it.
    if (
        has_analysis_intent
        and not has_data_words
        and not has_calculation_words
    ):
        tools = [
            tool
            for tool in tools
            if tool == "data_analysis" or tool == "rag"
        ]

    # ---------------------------------------------------------
    # Calculator routing
    # ---------------------------------------------------------
    # SQL can directly perform standard aggregates such as sums, counts,
    # averages, minimums, and maximums.
    if not has_calculation_words or has_sql_aggregate:
        tools = [
            tool
            for tool in tools
            if tool != "calculator"
        ]

    # ---------------------------------------------------------
    # Ensure SQL for calculations requiring business data
    # ---------------------------------------------------------
    if (
        has_calculation_words
        and has_data_words
        and not policy_only_question
        and not has_company_info_intent
        and not has_business_trend_intent
    ):
        if "sql" not in tools:
            tools.insert(0, "sql")

        if not has_sql_aggregate and "calculator" not in tools:
            tools.append("calculator")

    # Remove duplicates while preserving order.
    seen = set()
    return [
        tool
        for tool in tools
        if not (tool in seen or seen.add(tool))
    ]


def generate_sql_query(user_query: str) -> str | None:
    """Generate safe, read-only SQL for supported business questions."""

    q = user_query.lower()

    # ---------------------------------------------------------
    # Sales revenue trend over time
    # Kept available for explicit SQL retrieval requests.
    # ---------------------------------------------------------
    if (
        "revenue" in q
        and any(
            phrase in q
            for phrase in (
                "trend",
                "over time",
                "monthly",
                "by month",
                "month-by-month",
            )
        )
        and not any(
            phrase in q
            for phrase in (
                "inventory cost",
                "inventory costs",
                "stock cost",
            )
        )
    ):
        return """
        SELECT
            strftime('%Y-%m', date) AS sales_month,
            SUM(revenue) AS total_revenue,
            COUNT(*) AS transaction_count
        FROM sales
        GROUP BY strftime('%Y-%m', date)
        ORDER BY sales_month
        """.strip()

    # ---------------------------------------------------------
    # June-to-July revenue comparison
    # ---------------------------------------------------------
    if (
        "june" in q
        and "july" in q
        and "revenue" in q
        and any(
            word in q
            for word in (
                "percentage",
                "percent",
                "increase",
                "growth",
                "compare",
                "change",
            )
        )
    ):
        return """
        SELECT
            SUM(
                CASE
                    WHEN strftime('%m', date) = '06'
                    THEN revenue
                    ELSE 0
                END
            ) AS june_revenue,
            SUM(
                CASE
                    WHEN strftime('%m', date) = '07'
                    THEN revenue
                    ELSE 0
                END
            ) AS july_revenue
        FROM sales
        """.strip()

    # ---------------------------------------------------------
    # July average revenue per sale
    # ---------------------------------------------------------
    if (
        "july" in q
        and "revenue" in q
        and any(word in q for word in ("average", "avg", "mean"))
    ):
        return """
        SELECT
            AVG(revenue) AS average_revenue_per_sale
        FROM sales
        WHERE strftime('%m', date) = '07'
        """.strip()

    # ---------------------------------------------------------
    # July revenue
    # ---------------------------------------------------------
    if "july" in q and "revenue" in q:
        return """
        SELECT
            SUM(revenue) AS july_revenue
        FROM sales
        WHERE strftime('%m', date) = '07'
        """.strip()

    # ---------------------------------------------------------
    # June revenue
    # ---------------------------------------------------------
    if "june" in q and "revenue" in q:
        return """
        SELECT
            SUM(revenue) AS june_revenue
        FROM sales
        WHERE strftime('%m', date) = '06'
        """.strip()

    # ---------------------------------------------------------
    # Inventory cost increase/comparison
    # ---------------------------------------------------------
    if (
        "inventory" in q
        and "cost" in q
        and "july" in q
        and any(
            word in q
            for word in (
                "increase",
                "increased",
                "growth",
                "change",
                "compare",
                "comparison",
                "why",
            )
        )
    ):
        return """
        SELECT
            SUM(
                CASE
                    WHEN strftime('%m', date) = '06'
                    THEN total_cost
                    ELSE 0
                END
            ) AS june_inventory_cost,
            SUM(
                CASE
                    WHEN strftime('%m', date) = '07'
                    THEN total_cost
                    ELSE 0
                END
            ) AS july_inventory_cost
        FROM inventory
        """.strip()

    # ---------------------------------------------------------
    # July inventory cost
    # ---------------------------------------------------------
    if (
        "inventory" in q
        and "cost" in q
        and "july" in q
    ):
        return """
        SELECT
            SUM(total_cost) AS july_inventory_cost
        FROM inventory
        WHERE strftime('%m', date) = '07'
        """.strip()

    # ---------------------------------------------------------
    # June inventory cost
    # ---------------------------------------------------------
    if (
        "inventory" in q
        and "cost" in q
        and "june" in q
    ):
        return """
        SELECT
            SUM(total_cost) AS june_inventory_cost
        FROM inventory
        WHERE strftime('%m', date) = '06'
        """.strip()

    # ---------------------------------------------------------
    # General inventory summary
    # ---------------------------------------------------------
    if (
        "inventory" in q
        and any(
            phrase in q
            for phrase in (
                "summary",
                "summarize",
                "overview",
                "inventory levels",
                "stock levels",
                "how much inventory",
            )
        )
        and "cost" not in q
        and "june" not in q
        and "july" not in q
    ):
        return """
        SELECT
            COUNT(*) AS inventory_records,
            COUNT(DISTINCT product_id) AS distinct_products,
            SUM(quantity) AS total_recorded_quantity,
            SUM(total_cost) AS total_recorded_cost
        FROM inventory
        """.strip()

    return None
