
import os
import re

import httpx
import streamlit as st


# ---------------------------------------------------------
# Page configuration
# ---------------------------------------------------------
st.set_page_config(
    page_title="Enterprise AI Operations Agent",
    page_icon="📊",
    layout="wide",
)

st.title("Enterprise AI Operations Agent")
st.caption(
    "Ask questions about business operations, inventory, sales, "
    "vendors, policies, and trends."
)


# ---------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------
def format_label(value):
    """Convert database-style names into readable labels."""
    return str(value).replace("_", " ").strip().title()


def format_value(value, column_name=""):
    """Format values for display without changing their meaning."""
    if value is None:
        return "—"

    if isinstance(value, bool):
        return "Yes" if value else "No"

    if isinstance(value, int):
        return f"{value:,}"

    if isinstance(value, float):
        name = str(column_name).lower()

        if any(
            word in name
            for word in (
                "cost",
                "revenue",
                "price",
                "amount",
                "sales",
                "profit",
                "expense",
            )
        ):
            return f"{value:,.2f}"

        if value.is_integer():
            return f"{value:,.0f}"

        return f"{value:,.2f}"

    if isinstance(value, (dict, list, tuple)):
        return str(value)

    return str(value)


def make_table(columns, rows):
    """Convert SQL rows into readable table records."""
    formatted_rows = []

    for row in rows:
        if isinstance(row, dict):
            formatted_rows.append(
                {
                    format_label(key): format_value(value, key)
                    for key, value in row.items()
                }
            )
        elif isinstance(row, (list, tuple)):
            formatted_rows.append(
                {
                    format_label(column): format_value(value, column)
                    for column, value in zip(columns, row)
                }
            )

    return formatted_rows


def get_sql_evidence(evidence):
    """Find structured SQL results in the API evidence."""
    for item in evidence:
        if (
            isinstance(item, dict)
            and str(item.get("source", "")).lower() == "sql"
        ):
            columns = item.get("columns") or []
            rows = item.get("rows") or []

            if columns and rows:
                return item

    return None


# ---------------------------------------------------------
# Answer rendering
# ---------------------------------------------------------
def render_sql_answer(item):
    """Render structured SQL output directly in the Answer section."""
    columns = item.get("columns") or []
    rows = item.get("rows") or []

    if not columns or not rows:
        st.info(
            item.get(
                "summary",
                "The SQL tool did not return tabular results.",
            )
        )
        return

    # Single-row aggregate results are easier to read as Metric / Value.
    if len(rows) == 1 and isinstance(rows[0], (list, tuple)):
        table_rows = [
            {
                "Metric": format_label(column),
                "Value": format_value(value, column),
            }
            for column, value in zip(columns, rows[0])
        ]

        st.dataframe(
            table_rows,
            hide_index=True,
            use_container_width=True,
        )

    else:
        # Trends and multi-row results retain their column structure.
        table_rows = make_table(columns, rows)

        if table_rows:
            st.dataframe(
                table_rows,
                hide_index=True,
                use_container_width=True,
            )
        else:
            st.info("The SQL result could not be converted into a table.")

    row_count = item.get("row_count")
    if row_count is not None:
        st.caption(f"Rows returned: {row_count:,}")


def render_answer(answer, evidence, tools_used):
    """Choose the clearest answer format based on available results."""
    sql_item = get_sql_evidence(evidence)

    if sql_item:
        st.markdown("**Structured results**")
        render_sql_answer(sql_item)

        # Keep a separate textual explanation for combined analysis results.
        # Avoid repeating a SQL fallback summary that merely lists table values.
        uses_analysis = any(
            str(tool).lower() == "data_analysis"
            for tool in tools_used
        )

        if uses_analysis and answer:
            normalized_answer = str(answer).strip()
            if (
                normalized_answer
                and not normalized_answer.lower().startswith(
                    "based on sql data:"
                )
            ):
                st.markdown("**Analysis**")
                st.markdown(normalized_answer)

        return

    # For document and policy questions, show the complete answer supplied
    # by the backend. Do not truncate it in the frontend.
    if answer:
        st.markdown(str(answer))
    else:
        st.info("No answer text was returned by the backend.")


# ---------------------------------------------------------
# Evidence rendering
# ---------------------------------------------------------

def clean_evidence_text(value, max_chars=900):
    """Validate evidence without altering source wording or boundaries."""
    if not isinstance(value, str):
        return ""

    text = value.strip()
    if not text or len(text) > max_chars:
        return ""

    if text.casefold() in {
        "emergency restocking",
        "escalation and emergency restocking",
        "purchase approval",
        "reorder thresholds",
        "stock variance and reconciliation",
        "inventory governance",
        "purpose and scope",
    }:
        return ""

    # Reject snippets that appear to be flattened warehouse or numeric tables.
    table_markers = (
        "current warehouse position",
        "warehouse recorded quantity recorded cost",
    )
    if any(marker in text.lower() for marker in table_markers):
        return ""

    compact = re.sub(r"\s+", "", text)
    digit_count = sum(character.isdigit() for character in compact)
    alpha_count = sum(character.isalpha() for character in compact)

    if len(compact) > 30 and digit_count > alpha_count:
        return ""

    # Malformed source is hidden, not heuristically repaired for display.
    if re.search(
        r"\b(?=[A-Za-z]{20,}\b)[A-Za-z]*(?:and|with|the|for|before|"
        r"after|from|source|policy)[A-Za-z]*\b",
        text,
        flags=re.IGNORECASE,
    ) or re.search(r"(?<=[,.;!?])(?=[A-Za-z])", text):
        return ""

    # Detect concatenated table values such as RawMaterials39248,751.
    concatenated_tokens = re.findall(
        r"\b[A-Za-z]{3,}\d{3,}[A-Za-z]?",
        text,
    )
    if len(concatenated_tokens) >= 2:
        return ""

    return text



def get_evidence_content(item):
    """Return the first usable text excerpt from an evidence record."""
    if not isinstance(item, dict):
        return ""

    for field in ("excerpt", "text", "content", "summary"):
        cleaned = clean_evidence_text(item.get(field))
        if cleaned:
            return cleaned

    return ""


def evidence_is_displayable(item):
    """Hide evidence records that contain no meaningful displayable content."""
    if not isinstance(item, dict):
        return bool(str(item).strip())

    source = str(item.get("source", "")).strip().lower()

    if source == "sql":
        return bool(
            item.get("summary")
            or (item.get("columns") and item.get("rows"))
            or item.get("row_count") is not None
        )

    columns = item.get("columns") or []
    rows = item.get("rows") or []

    return bool(
        get_evidence_content(item)
        or (columns and rows)
    )


def render_evidence(evidence):
    """Display only meaningful, cleaned supporting evidence."""
    visible_items = [
        item for item in (evidence or [])
        if evidence_is_displayable(item)
    ]
    if not visible_items:
        return

    st.subheader("Supporting Evidence")

    for index, item in enumerate(visible_items, start=1):
        if not isinstance(item, dict):
            st.write(str(item).strip())
            continue

        source = str(item.get("source", "Other")).strip().lower() or "other"
        document = str(item.get("document") or "").strip()
        evidence_label = f"Evidence {index}: {format_label(source)}"
        if document:
            evidence_label += f" — {document}"

        with st.expander(
            evidence_label,
            expanded=False,
        ):
            # SQL output is already shown in the Answer section. Show metadata
            # here instead of duplicating the full table.
            if source == "sql":
                summary = clean_evidence_text(item.get("summary"))
                if summary:
                    st.write(summary)

                row_count = item.get("row_count")
                if row_count is not None:
                    st.caption(f"Rows returned: {row_count:,}")

                columns = item.get("columns") or []
                if columns:
                    st.caption(
                        "Columns: "
                        + ", ".join(format_label(column) for column in columns)
                    )
                continue

            # Prefer the first usable text field and never render empty or
            # visibly corrupted excerpts.
            content = get_evidence_content(item)
            if content:
                st.markdown(content)
            else:
                columns = item.get("columns") or []
                rows = item.get("rows") or []
                if columns and rows:
                    table_rows = make_table(columns, rows)
                    if table_rows:
                        st.dataframe(
                            table_rows,
                            hide_index=True,
                            use_container_width=True,
                        )

            page = item.get("page")
            if page is not None:
                st.caption(f"Page: {page}")

            alternate_sources = [
                f"{reference.get('document')}"
                + (
                    f" (page {reference['page']})"
                    if reference.get("page") is not None
                    else ""
                )
                for reference in item.get("also_in", [])
                if isinstance(reference, dict) and reference.get("document")
            ]
            if alternate_sources:
                st.caption("Also in: " + ", ".join(alternate_sources))

            row_count = item.get("row_count")
            if row_count is not None:
                st.caption(f"Rows returned: {row_count:,}")


# ---------------------------------------------------------
# Sidebar: API connection
# ---------------------------------------------------------
st.sidebar.header("Connection")

api_url = st.sidebar.text_input(
    "API URL",
    value=os.getenv(
        "API_URL",
        os.getenv("BACKEND_URL", "http://127.0.0.1:8000"),
    ),
).strip().rstrip("/")

if st.sidebar.button("Check API health"):
    if not api_url:
        st.sidebar.error("Enter a valid API URL.")
    else:
        try:
            health_response = httpx.get(
                f"{api_url}/health",
                timeout=5,
            )

            if health_response.is_success:
                st.sidebar.success("Backend is reachable.")
            else:
                st.sidebar.error(
                    f"Backend returned HTTP {health_response.status_code}."
                )

        except httpx.HTTPError:
            st.sidebar.error(
                "Cannot reach the backend. Check the API URL and server."
            )


# ---------------------------------------------------------
# Question input
# ---------------------------------------------------------
with st.form("question_form"):
    question = st.text_area(
        "Ask an operational question",
        placeholder=(
            "Examples:\n"
            "- Summarize recorded inventory levels.\n"
            "- What was July revenue?\n"
            "- Show the trend analysis for sales revenue.\n"
            "- What is the inventory reorder policy?"
        ),
        height=130,
    )

    submitted = st.form_submit_button(
        "Submit question",
        type="primary",
        use_container_width=True,
    )


# ---------------------------------------------------------
# Submit question to FastAPI
# ---------------------------------------------------------
if submitted:
    if not api_url:
        st.error("Enter a valid API URL in the sidebar.")

    elif not question.strip():
        st.warning("Please enter a question.")

    else:
        response_data = None

        with st.spinner("Analyzing your question..."):
            try:
                response = httpx.post(
                    f"{api_url}/chat",
                    json={"query": question.strip()},
                    timeout=60,
                )

                if response.status_code == 200:
                    response_data = response.json()

                elif response.status_code == 422:
                    st.error(
                        "The request was rejected as invalid. "
                        "Please check your question and try again."
                    )

                elif response.status_code == 500:
                    st.error(
                        "The backend encountered an internal error. "
                        "Check the server logs for details."
                    )

                else:
                    st.error(
                        f"The API returned HTTP {response.status_code}."
                    )

            except httpx.ConnectError:
                st.error(
                    "Could not connect to the backend. "
                    "Ensure FastAPI is running and the API URL is correct."
                )

            except httpx.TimeoutException:
                st.error(
                    "The request timed out. Try again or check the backend."
                )

            except httpx.HTTPError:
                st.error(
                    "A network error occurred while contacting the API."
                )

            except ValueError:
                st.error(
                    "The backend returned an invalid JSON response."
                )

        # -------------------------------------------------
        # Display response
        # -------------------------------------------------
        if response_data:
            answer = response_data.get(
                "answer",
                "No answer was returned.",
            )
            evidence = response_data.get("evidence") or []
            tools_used = response_data.get("tools_used") or []
            verification = response_data.get("verification") or {}
            errors = response_data.get("errors") or []
            latency = response_data.get("latency") or {}

            st.divider()
            st.subheader("Answer")

            render_answer(
                answer=answer,
                evidence=evidence,
                tools_used=tools_used,
            )

            if tools_used:
                st.caption(
                    "Tools used: "
                    + ", ".join(
                        format_label(tool) for tool in tools_used
                    )
                )

            render_evidence(evidence)

            # ---------------------------------------------
            # Verification status
            # ---------------------------------------------
            st.subheader("Verification")

            if verification.get("ok", False):
                st.success("Answer passed verification.")
            else:
                st.warning(
                    "The answer could not be fully verified. "
                    "Review the evidence before relying on it."
                )

            attempts = verification.get("attempts")
            if attempts is not None:
                st.caption(f"Verification attempts: {attempts}")

            reasons = verification.get("reasons") or []
            if reasons:
                for reason in reasons:
                    st.write(f"- {reason}")

            # ---------------------------------------------
            # Processing errors and warnings
            # ---------------------------------------------
            if errors:
                with st.expander("Processing warnings and errors"):
                    for error in errors:
                        st.warning(error)

            # ---------------------------------------------
            # Performance details
            # ---------------------------------------------
            if latency:
                with st.expander("Performance details"):
                    for name, seconds in latency.items():
                        try:
                            st.write(
                                f"{format_label(name)}: "
                                f"{float(seconds):.3f} s"
                            )
                        except (TypeError, ValueError):
                            st.write(
                                f"{format_label(name)}: {seconds}"
                            )
