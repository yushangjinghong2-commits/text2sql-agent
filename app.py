from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Callable

import streamlit as st

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from text2sql_agent.agent import Text2SQLAgent
from text2sql_agent.db_interface import SQLiteInterface
from text2sql_agent.schema_graph import SchemaGraphBuilder


SPIDER_DB_ROOT = ROOT.parent / "spider" / "spider" / "database" / "spider_data" / "database"
SAMPLE_DB = ROOT / "sample.sqlite"


def init_state() -> None:
    st.session_state.setdefault("history", [])
    st.session_state.setdefault("selected_index", None)
    st.session_state.setdefault("example_question", "")
    st.session_state.setdefault("example_options", [])
    st.session_state.setdefault("question_text", "")
    st.session_state.setdefault("current_progress_events", [])


def sync_example_to_question() -> None:
    selected = st.session_state.get("example_question")
    if selected:
        st.session_state.question_text = selected


def discover_databases() -> dict[str, str]:
    choices: dict[str, str] = {}
    if SAMPLE_DB.exists():
        choices["sample.sqlite"] = str(SAMPLE_DB)
    if SPIDER_DB_ROOT.exists():
        for sqlite_path in sorted(SPIDER_DB_ROOT.glob("*/*.sqlite")):
            label = f"Spider / {sqlite_path.parent.name}"
            choices[label] = str(sqlite_path)
    return choices


def build_schema_summary(db_path: str) -> dict[str, Any]:
    db = SQLiteInterface(db_path)
    db.connect()
    try:
        graph = SchemaGraphBuilder().build(db)
        tables = []
        for table_name, table in graph.tables.items():
            quoted_table = SQLiteInterface._quote_identifier(table_name)
            try:
                row_count = db._fetchall(f"SELECT COUNT(*) FROM {quoted_table}")[0][0]
            except sqlite3.Error:
                row_count = None
            tables.append(
                {
                    "table": table_name,
                    "rows": row_count,
                    "columns": [
                        {
                            "name": column.name,
                            "type": column.data_type,
                            "pk": column.primary_key,
                        }
                        for column in table.columns
                    ],
                    "primary_keys": table.primary_keys,
                    "foreign_keys": [
                        f"{fk.source_table}.{fk.source_column} = {fk.target_table}.{fk.target_column}"
                        for fk in table.foreign_keys
                    ],
                }
            )
        return {
            "table_count": len(graph.tables),
            "foreign_key_count": len(graph.foreign_keys),
            "total_row_count": sum(table["rows"] or 0 for table in tables),
            "tables": tables,
        }
    finally:
        db.close()


def fetch_table_preview(db_path: str, table_name: str, limit: int = 30) -> dict[str, Any]:
    db = SQLiteInterface(db_path)
    quoted_table = SQLiteInterface._quote_identifier(table_name)
    db.connect()
    try:
        table = db.get_table_info(table_name)
        rows = db._fetchall(f"SELECT * FROM {quoted_table} LIMIT {int(limit)}")
        return {
            "columns": [
                {
                    "name": column.name,
                    "type": column.data_type,
                    "primary_key": column.primary_key,
                    "not_null": column.not_null,
                }
                for column in table.columns
            ],
            "primary_keys": table.primary_keys,
            "foreign_keys": [
                f"{fk.source_table}.{fk.source_column} = {fk.target_table}.{fk.target_column}"
                for fk in table.foreign_keys
            ],
            "rows": [
                {table.columns[idx].name: display_value(value) for idx, value in enumerate(row)}
                for row in rows
            ],
        }
    except sqlite3.Error as exc:
        return {
            "columns": [],
            "primary_keys": [],
            "foreign_keys": [],
            "rows": [],
            "error": str(exc),
        }
    finally:
        db.close()


def run_agent(
    db_path: str,
    question: str,
    use_llm: bool,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    started = time.time()
    payload = Text2SQLAgent(db_path, use_llm=use_llm).run(question, progress_callback=progress_callback)
    payload["_ui_elapsed_seconds"] = round(time.time() - started, 3)
    payload["_ui_db_path"] = db_path
    return payload


def display_value(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def rows_to_records(
    rows: list[list[Any]] | list[tuple[Any, ...]],
    columns: list[str] | None = None,
) -> list[dict[str, Any]]:
    records = []
    for idx, row in enumerate(rows):
        row_record = {"#": idx + 1}
        for col_idx, value in enumerate(row):
            column_name = columns[col_idx] if columns and col_idx < len(columns) else f"col_{col_idx + 1}"
            row_record[column_name] = display_value(value)
        records.append(row_record)
    return records


def render_metric_card(label: str, value: Any) -> None:
    st.metric(label, value if value not in (None, "") else "-")


def render_final_answer(payload: dict[str, Any]) -> None:
    execution = payload.get("execution") or {}
    sql_candidate = payload.get("sql_candidate") or {}
    rows = execution.get("rows") or []
    columns = execution.get("columns") or []

    st.markdown("#### Final Answer")
    if execution.get("ok"):
        if rows:
            st.write("Answer")
            st.dataframe(rows_to_records(rows[:8], columns), width="stretch", hide_index=True, height=220)
        else:
            st.info("No rows returned.")
    else:
        st.error(execution.get("error") or "Execution failed.")

    st.write("SQL")
    st.code(sql_candidate.get("sql", ""), language="sql")


MODULE_LABELS = {
    "schema": "1. Schema Build",
    "retrieval": "2. Retrieval",
    "routing": "3. Routing",
    "direct_generation": "4A. Direct SQL Generation",
    "decomposition": "4B. Decomposition",
    "planning": "5B. Planning",
    "sql_generation": "6B. SQL Generation",
    "validation": "7. Validation",
    "execution": "8. Execution",
    "fallback_to_pipeline": "Fallback",
    "repair": "9. Repair",
}


def compact_result(value: Any, *, depth: int = 0) -> Any:
    if depth >= 3:
        return str(value)[:500]
    if isinstance(value, dict):
        compacted = {}
        for key, item in list(value.items())[:16]:
            if isinstance(item, str) and len(item) > 1500:
                compacted[key] = item[:1500] + "... [truncated in UI]"
            else:
                compacted[key] = compact_result(item, depth=depth + 1)
        return compacted
    if isinstance(value, (list, tuple)):
        items = [compact_result(item, depth=depth + 1) for item in list(value)[:10]]
        if len(value) > 10:
            items.append(f"... {len(value) - 10} more items")
        return items
    if isinstance(value, str) and len(value) > 1500:
        return value[:1500] + "... [truncated in UI]"
    return value


def progress_events_from_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    events = payload.get("_ui_progress_events")
    if events:
        return events

    plan = payload.get("plan") or {}
    trace = plan.get("react_trace") or []
    derived_events = []
    for step in trace:
        derived_events.append(
            {
                "module": step.get("action", "trace_step"),
                "status": step.get("status", "unknown"),
                "message": step.get("thought", ""),
                "result": step.get("result"),
            }
        )
    return derived_events


def render_progress_panel(events: list[dict[str, Any]], *, is_live: bool = False) -> None:
    with st.container(border=True):
        st.subheader("Module Progress")
        st.caption("Live module status and intermediate outputs from the current agent run.")
        if is_live:
            st.markdown(
                """
                <div class="loading-strip">
                    <span class="loading-spinner"></span>
                    <span>Agent is running. Waiting for the current module to finish...</span>
                </div>
                """,
                unsafe_allow_html=True,
            )
        if not events:
            st.markdown(
                """
                <div class="output-empty">
                    Run a query to see schema build, retrieval, routing, generation, validation, execution and repair progress.
                </div>
                """,
                unsafe_allow_html=True,
            )
            return

        current = events[-1]
        completed = len({event.get("module") for event in events if event.get("status") in {"success", "failed"}})
        progress_value = 1.0 if not is_live else min(0.98, completed / 8)
        st.progress(progress_value, text="Running..." if is_live else "Completed")

        current_module = MODULE_LABELS.get(current.get("module"), current.get("module", "module"))
        status = current.get("status", "unknown")
        st.markdown(f"**Current module:** `{current_module}`")
        st.markdown(f"**Status:** `{status}`")
        st.caption(current.get("message", ""))

        for step_no, event in enumerate(events, start=1):
            module_name = MODULE_LABELS.get(event.get("module"), event.get("module", "module"))
            step_status = event.get("status", "unknown")
            title = f"{step_no}. {module_name} [{step_status}]"
            with st.expander(title, expanded=step_no == len(events)):
                st.write(event.get("message", ""))
                result = compact_result(event.get("result"))
                if isinstance(result, dict) and "sql" in result:
                    st.write("SQL")
                    st.code(result.get("sql") or "", language="sql")
                if result not in (None, {}, []):
                    st.write("Module result")
                    st.json(result)


def render_payload(payload: dict[str, Any]) -> None:
    routing = payload.get("routing") or {}
    execution = payload.get("execution") or {}
    sql_candidate = payload.get("sql_candidate") or {}
    plan = payload.get("plan") or {}
    decomposition = payload.get("decomposition") or {}

    top_cols = st.columns(5)
    with top_cols[0]:
        render_metric_card("Route", routing.get("route"))
    with top_cols[1]:
        render_metric_card("Execution", "OK" if execution.get("ok") else "Failed")
    with top_cols[2]:
        render_metric_card("Rows", len(execution.get("rows") or []))
    with top_cols[3]:
        render_metric_card("LLM", payload.get("runtime", {}).get("use_llm"))
    with top_cols[4]:
        render_metric_card("Elapsed", f"{payload.get('_ui_elapsed_seconds', 0)}s")

    st.subheader("Generated SQL")
    st.code(sql_candidate.get("sql", ""), language="sql")

    st.subheader("Execution Result")
    if execution.get("ok"):
        rows = execution.get("rows") or []
        columns = execution.get("columns") or []
        if rows:
            st.dataframe(rows_to_records(rows, columns), width="stretch", hide_index=True, height=360)
        else:
            st.info("SQL executed successfully and returned no rows.")
    else:
        st.error(execution.get("error") or "Execution failed.")

    tabs = st.tabs(["Routing", "Retrieval", "Decomposition", "Plan", "Trace", "Raw Payload"])

    with tabs[0]:
        st.json(routing)

    with tabs[1]:
        trace = plan.get("react_trace") or []
        retrieval_step = next((step for step in trace if step.get("action") == "retrieve_context"), None)
        if retrieval_step:
            result = retrieval_step.get("result") or {}
            st.write("Schema hits")
            st.dataframe(result.get("schema_hits") or [], width="stretch")
            st.write("Value hits")
            st.dataframe(result.get("value_hits") or [], width="stretch")
        else:
            st.info("Direct route did not store a retrieval trace in the plan.")

    with tabs[2]:
        st.json(decomposition)

    with tabs[3]:
        compact_plan = {
            key: plan.get(key)
            for key in [
                "complexity_label",
                "selected_tables",
                "selected_columns",
                "join_path",
                "aggregation",
                "order_by",
                "ordering_target",
                "ordering_direction",
                "limit_value",
                "nested_strategy",
            ]
        }
        st.json(compact_plan)

    with tabs[4]:
        trace = plan.get("react_trace") or []
        for step_no, step in enumerate(trace, start=1):
            status = step.get("status", "unknown")
            title = f"{step_no}. {step.get('action', 'step')} [{status}]"
            with st.expander(title, expanded=step_no <= 3):
                st.write(step.get("thought", ""))
                if step.get("failure_reason"):
                    st.error(step["failure_reason"])
                st.json(step.get("result"))

    with tabs[5]:
        st.download_button(
            "Download JSON trace",
            json.dumps(payload, ensure_ascii=False, indent=2),
            file_name="text2sql_trace.json",
            mime="application/json",
        )
        st.json(payload)


def render_schema_panel(db_path: str) -> None:
    schema = build_schema_summary(db_path)
    st.caption(f"{schema['table_count']} tables, {schema['foreign_key_count']} foreign keys")
    for table in schema["tables"][:12]:
        with st.expander(table["table"], expanded=False):
            st.dataframe(table["columns"], width="stretch", hide_index=True)
            if table["primary_keys"]:
                st.write("Primary keys:", ", ".join(table["primary_keys"]))
            if table["foreign_keys"]:
                st.write("Foreign keys")
                for fk in table["foreign_keys"]:
                    st.code(fk)


def render_database_browser(db_path: str) -> None:
    schema = build_schema_summary(db_path)
    tables = [table["table"] for table in schema["tables"]]
    with st.container(border=True):
        st.subheader("Database Browser")
        st.caption("Inspect tables, columns, keys, and sample rows from the selected SQLite database.")
        if not tables:
            st.warning("No tables were found in the selected SQLite database.")
            return
        header_cols = st.columns([0.24, 0.76], gap="large")
        with header_cols[0]:
            st.metric("Tables", schema["table_count"])
            st.metric("Rows", f"{schema.get('total_row_count', 0):,}")
            st.metric("Foreign Keys", schema["foreign_key_count"])
            st.write("Tables in database")
            st.dataframe(
                [
                    {
                        "table": table["table"],
                        "rows": table.get("rows"),
                        "columns": len(table["columns"]),
                    }
                    for table in schema["tables"]
                ],
                width="stretch",
                hide_index=True,
                height=240,
            )
            selected_table = st.selectbox("Inspect table", tables, key=f"inspect_{db_path}")
            preview = fetch_table_preview(db_path, selected_table)
            if preview.get("error"):
                st.error(preview["error"])
                return
            st.write("Primary keys")
            if preview["primary_keys"]:
                st.code(", ".join(preview["primary_keys"]))
            else:
                st.info("No primary key declared.")
            st.write("Foreign keys")
            if preview["foreign_keys"]:
                for fk in preview["foreign_keys"]:
                    st.code(fk)
            else:
                st.info("No foreign keys declared on this table.")
        with header_cols[1]:
            st.write(f"Table contents: `{selected_table}`")
            rows = preview["rows"]
            if rows:
                st.dataframe(rows, width="stretch", hide_index=True, height=420)
            else:
                st.info("This table has no rows to preview.")

            metadata_tabs = st.tabs(["Column Metadata", "Raw Column JSON"])
            with metadata_tabs[0]:
                st.dataframe(preview["columns"], width="stretch", hide_index=True, height=220)
            with metadata_tabs[1]:
                st.json(preview["columns"])


def main() -> None:
    st.set_page_config(page_title="Text2SQL Agent Demo", layout="wide")
    init_state()

    st.markdown(
        """
        <style>
        :root {
            --demo-bg: #f6f8fb;
            --demo-border: #dbe3ef;
            --demo-muted: #64748b;
            --demo-text: #0f172a;
            --demo-primary: #2563eb;
            --sidebar-width: 260px;
            --main-max-width: 1600px;
        }
        html, body, .stApp, [data-testid="stAppViewContainer"] {
            background: var(--demo-bg);
            overflow-x: hidden;
            font-size: 16px;
        }
        header[data-testid="stHeader"],
        div[data-testid="stToolbar"],
        #MainMenu,
        footer {
            display: none !important;
            height: 0 !important;
            visibility: hidden !important;
        }
        section[data-testid="stMain"],
        [data-testid="stAppViewContainer"] > .main,
        [data-testid="stAppViewContainer"] main {
            width: calc(100vw - var(--sidebar-width)) !important;
            max-width: none !important;
            min-width: 0 !important;
            margin-left: 0 !important;
            transform: none !important;
        }
        section[data-testid="stMain"] > div,
        [data-testid="stAppViewContainer"] > .main > div,
        [data-testid="stAppViewContainer"] main > div {
            width: 100% !important;
            max-width: none !important;
        }
        div[data-testid="stMainBlockContainer"],
        .main .block-container,
        .block-container {
            width: min(calc(100vw - var(--sidebar-width)), var(--main-max-width)) !important;
            max-width: min(calc(100vw - var(--sidebar-width)), var(--main-max-width)) !important;
            min-width: min(900px, calc(100vw - var(--sidebar-width))) !important;
            padding: 12px 32px 44px;
            margin: 0 auto;
            box-sizing: border-box;
            transform: none !important;
        }
        section[data-testid="stSidebar"],
        [data-testid="stSidebar"] {
            width: var(--sidebar-width) !important;
            min-width: var(--sidebar-width) !important;
            max-width: var(--sidebar-width) !important;
        }
        [data-testid="stSidebar"] > div:first-child {
            width: var(--sidebar-width) !important;
            min-width: var(--sidebar-width) !important;
        }
        [data-testid="stSidebarContent"] {
            width: var(--sidebar-width) !important;
            padding: 22px 16px;
            background: #edf2f8;
            border-right: 1px solid var(--demo-border);
        }
        h1 {
            font-size: 24px !important;
            line-height: 1.25 !important;
            margin-bottom: 0.2rem !important;
            color: var(--demo-text);
        }
        h2 {
            font-size: 20px !important;
        }
        h3 {
            font-size: 18px !important;
        }
        p, li, label {
            font-size: 14px !important;
            color: var(--demo-text);
        }
        .app-subtitle {
            color: var(--demo-muted);
            font-size: 14px;
            margin: 0 0 20px;
        }
        .section-caption {
            color: var(--demo-muted);
            font-size: 13px;
            margin-top: -0.35rem;
        }
        div[data-testid="stVerticalBlockBorderWrapper"] {
            width: 100%;
            background: #ffffff;
            border: 1px solid var(--demo-border);
            border-radius: 16px;
            box-shadow: 0 12px 32px rgba(15, 23, 42, 0.06);
            padding: 6px;
        }
        div[data-testid="stMetric"] {
            background: #f8fafc;
            border: 1px solid var(--demo-border);
            border-radius: 12px;
            padding: 0.75rem 0.9rem;
        }
        div[data-testid="stMetricValue"] {
            font-size: 18px !important;
        }
        .stTextInput input,
        .stSelectbox div[data-baseweb="select"] {
            min-height: 36px;
            font-size: 14px;
            border-radius: 8px;
        }
        .stTextArea textarea {
            min-height: 156px;
            font-size: 15px;
            line-height: 1.5;
            border-radius: 10px;
        }
        .stButton > button {
            height: 40px;
            min-height: 40px;
            border-radius: 10px;
            font-size: 14px;
            font-weight: 600;
        }
        .stButton > button[kind="primary"] {
            background: var(--demo-primary);
            border-color: var(--demo-primary);
            box-shadow: 0 8px 18px rgba(37, 99, 235, 0.22);
        }
        .stTabs [data-baseweb="tab"] {
            font-size: 14px;
            padding: 0.7rem 1rem;
        }
        div[data-testid="stDataFrame"] {
            border-radius: 12px;
            overflow: hidden;
            border: 1px solid var(--demo-border);
        }
        div[data-testid="stDataFrame"] * {
            font-size: 14px;
        }
        div[data-testid="stDataFrame"] [role="row"] {
            min-height: 34px;
        }
        .output-empty {
            min-height: 260px;
            display: flex;
            align-items: center;
            border: 1px dashed var(--demo-border);
            border-radius: 14px;
            background: #f8fafc;
            padding: 22px;
            color: var(--demo-muted);
            font-size: 14px;
        }
        .loading-strip {
            display: flex;
            align-items: center;
            gap: 12px;
            padding: 12px 14px;
            margin: 6px 0 14px;
            border: 1px solid #bfdbfe;
            border-radius: 12px;
            background: linear-gradient(135deg, #eff6ff 0%, #f8fafc 100%);
            color: #1e40af;
            font-size: 14px;
            font-weight: 700;
        }
        .loading-spinner {
            width: 18px;
            height: 18px;
            border: 3px solid #bfdbfe;
            border-top-color: var(--demo-primary);
            border-radius: 999px;
            animation: demo-spin 0.8s linear infinite;
            flex: 0 0 auto;
        }
        @keyframes demo-spin {
            to {
                transform: rotate(360deg);
            }
        }
        .control-panel-marker {
            display: none;
        }
        div[data-testid="column"]:has(.control-panel-marker) {
            position: sticky;
            top: 12px;
            align-self: flex-start;
        }
        div[data-testid="column"]:has(.control-panel-marker) textarea {
            min-height: 220px;
        }
        code, pre {
            white-space: pre-wrap !important;
            word-break: break-word !important;
        }
        .stCaptionContainer p {
            color: var(--demo-muted) !important;
            font-size: 13px !important;
        }
        [data-testid="stSidebar"] h1,
        [data-testid="stSidebar"] h2,
        [data-testid="stSidebar"] h3 {
            font-size: 16px !important;
            margin-top: 0.35rem !important;
        }
        [data-testid="stSidebar"] .stButton > button {
            height: 36px;
            min-height: 36px;
            justify-content: flex-start;
            font-size: 13px;
            border-radius: 8px;
        }
        @media (max-width: 900px) {
            section[data-testid="stMain"],
            [data-testid="stAppViewContainer"] > .main,
            [data-testid="stAppViewContainer"] main,
            div[data-testid="stMainBlockContainer"],
            .main .block-container,
            .block-container {
                width: 100% !important;
                min-width: 0 !important;
                max-width: 100% !important;
                padding: 18px 14px 32px;
            }
            section[data-testid="stSidebar"],
            [data-testid="stSidebar"],
            [data-testid="stSidebar"] > div:first-child,
            [data-testid="stSidebarContent"] {
                width: 260px !important;
                min-width: 260px !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.title("Text2SQL Agent Demo")
    st.markdown(
        '<p class="app-subtitle">Run natural-language questions on one SQLite database and inspect each reasoning step.</p>',
        unsafe_allow_html=True,
    )

    databases = discover_databases()
    if not databases:
        st.error("No SQLite database found. Put a .sqlite file under the project or Spider database directory.")
        return

    with st.sidebar:
        st.header("Database")
        database_labels = list(databases.keys())
        default_database = "Spider / baseball_1"
        default_db_index = database_labels.index(default_database) if default_database in database_labels else 0
        db_label = st.selectbox("SQLite database", database_labels, index=default_db_index)
        db_path = databases[db_label]
        st.text_input("Database path", db_path, disabled=True)
        use_llm = st.toggle("Use LLM modules", value=bool(os.getenv("TEXT2SQL_USE_LLM")))
        st.divider()
        st.header("Schema")
        sidebar_schema = build_schema_summary(db_path)
        st.metric("Tables", sidebar_schema["table_count"])
        st.metric("Rows", f"{sidebar_schema.get('total_row_count', 0):,}")
        st.metric("Foreign Keys", sidebar_schema["foreign_key_count"])
        table_names = [table["table"] for table in sidebar_schema["tables"]]
        st.caption("Tables")
        st.write(", ".join(table_names[:8]) if table_names else "-")
        if len(table_names) > 8:
            st.caption(f"+ {len(table_names) - 8} more tables in Database Browser")
        st.divider()
        st.header("History")
        if not st.session_state.history:
            st.caption("No query has been run yet.")
        else:
            for idx, payload in enumerate(reversed(st.session_state.history)):
                real_idx = len(st.session_state.history) - 1 - idx
                route = payload.get("routing", {}).get("route", "-")
                ok = payload.get("execution", {}).get("ok")
                label = f"{real_idx + 1}. {route} | {'OK' if ok else 'Failed'}"
                if st.button(label, key=f"history_{real_idx}", width="stretch"):
                    st.session_state.selected_index = real_idx
                st.caption(payload.get("question", "")[:90])

    if db_label == "Spider / baseball_1":
        examples = [
            "How many players are in the player table?",
            "List the top 10 teams by wins in 2010.",
            "Which players were inducted into the Hall of Fame and also had more than 500 career home runs?",
            "For each league in 2010, which team had the highest winning percentage?",
        ]
    else:
        examples = [
            "How many rows are in the largest table?",
            "List the first 10 records from the main table.",
            "Which table has the most records?",
            "Show records grouped by a relevant category.",
        ]

    if st.session_state.get("example_options") != examples:
        st.session_state.example_options = examples
        st.session_state.example_question = examples[0]
        st.session_state.question_text = examples[0]

    workspace_cols = st.columns([0.68, 0.32], gap="large")
    with workspace_cols[0]:
        render_database_browser(db_path)
        progress_slot = st.empty()
        output_slot = st.container()

    with workspace_cols[1]:
        st.markdown('<span class="control-panel-marker"></span>', unsafe_allow_html=True)
        with st.container(border=True):
            st.subheader("Control Panel")
            answer_slot = st.container()
            st.divider()
            st.caption("Write a natural-language question and run it against the selected database.")
            selected_example = st.selectbox(
                "Example question",
                examples,
                key="example_question",
                on_change=sync_example_to_question,
            )
            question = st.text_area("Question", key="question_text", height=220)
            run_clicked = st.button("Run Query", type="primary", width="stretch")
            clear_clicked = st.button("Clear History", width="stretch")

    if clear_clicked:
        st.session_state.history = []
        st.session_state.selected_index = None
        st.session_state.current_progress_events = []
        st.rerun()

    if run_clicked:
        if not question.strip():
            st.warning("Question cannot be empty.")
        else:
            progress_events: list[dict[str, Any]] = []
            with progress_slot.container():
                render_progress_panel(progress_events, is_live=True)

            def handle_progress(event: dict[str, Any]) -> None:
                module = event.get("module")
                status = event.get("status")
                if status in {"success", "failed"}:
                    replaced = False
                    for idx in range(len(progress_events) - 1, -1, -1):
                        if progress_events[idx].get("module") == module and progress_events[idx].get("status") == "running":
                            progress_events[idx] = event
                            replaced = True
                            break
                    if not replaced:
                        progress_events.append(event)
                else:
                    progress_events.append(event)
                st.session_state.current_progress_events = progress_events[:]
                with progress_slot.container():
                    render_progress_panel(progress_events, is_live=True)

            with st.spinner("Running agent..."):
                try:
                    payload = run_agent(
                        db_path,
                        question.strip(),
                        use_llm=use_llm,
                        progress_callback=handle_progress,
                    )
                    payload["_ui_progress_events"] = progress_events
                    st.session_state.history.append(payload)
                    st.session_state.selected_index = len(st.session_state.history) - 1
                except Exception as exc:
                    st.error(str(exc))

    selected_index = st.session_state.selected_index
    if selected_index is None and st.session_state.history:
        selected_index = len(st.session_state.history) - 1
    with answer_slot:
        if selected_index is not None and st.session_state.history:
            render_final_answer(st.session_state.history[selected_index])
        else:
            st.markdown("#### Final Answer")
            st.info("Run a query to see the final SQL and answer here.")

    with progress_slot.container():
        if selected_index is not None and st.session_state.history:
            render_progress_panel(progress_events_from_payload(st.session_state.history[selected_index]))
        else:
            render_progress_panel(st.session_state.current_progress_events)

    with output_slot:
        if selected_index is not None and st.session_state.history:
            with st.container(border=True):
                st.subheader("Run Output")
                render_payload(st.session_state.history[selected_index])
        else:
            with st.container(border=True):
                st.subheader("Run Output")
                st.markdown(
                    """
                    <div class="output-empty">
                        Generated SQL, execution result, routing, retrieval, decomposition, plan and trace logs will appear here.
                    </div>
                    """,
                    unsafe_allow_html=True,
                )


if __name__ == "__main__":
    main()
