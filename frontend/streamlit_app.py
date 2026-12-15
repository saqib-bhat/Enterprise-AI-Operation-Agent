
import os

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


# ---------------------------------------------------------
# Answer rendering
# ---------------------------------------------------------
def as_markdown(text):
    """Escape dollar signs, because Streamlit reads the text between two of them as a formula."""
    return str(text).replace("$", "\\$")


def render_answer(answer, evidence):
    """Show the answer text, then the full table when there are several rows."""
    if not answer:
        st.info("No answer text was returned by the backend.")
        return
    st.markdown(as_markdown(answer))
    for item in evidence or []:
        if isinstance(item, dict) and len(item.get("rows") or []) > 1:
            st.dataframe(make_table(item["columns"], item["rows"]), hide_index=True, width="stretch")


# ---------------------------------------------------------
# Evidence rendering
# ---------------------------------------------------------

def get_evidence_content(item):
    """Return the quoted text or the description of an evidence record."""
    return str(item.get("excerpt") or item.get("summary") or "").strip()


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
                if get_evidence_content(item):
                    st.markdown(as_markdown(get_evidence_content(item)))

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
                st.markdown(as_markdown(content))
            else:
                columns = item.get("columns") or []
                rows = item.get("rows") or []
                if columns and rows:
                    table_rows = make_table(columns, rows)
                    if table_rows:
                        st.dataframe(
                            table_rows,
                            hide_index=True,
                            width="stretch",
                        )

            if item.get("section"):
                st.caption(f"Section: {item['section']}")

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
        width="stretch",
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
                    "No verified answer is available for this question."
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
