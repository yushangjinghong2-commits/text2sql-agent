from __future__ import annotations

from .llm import OpenAICompatibleClient
from .models import RetrievalContext, RoutingDecision, SQLCandidate, SchemaGraph


def _rank_tables(retrieval_context: RetrievalContext | None) -> list[str]:
    if retrieval_context is None:
        return []
    ordered: list[str] = []
    for hit in retrieval_context.schema_hits + retrieval_context.value_hits:
        if hit.table and hit.table not in ordered:
            ordered.append(hit.table)
    return ordered


def render_selected_schema_summary(
    schema: SchemaGraph,
    table_names: list[str],
    *,
    max_tables: int = 3,
) -> str:
    selected = [name for name in table_names if name in schema.tables][:max_tables]
    if not selected:
        selected = list(schema.tables.keys())[:max_tables]
    lines: list[str] = []
    for table_name in selected:
        table = schema.tables[table_name]
        columns = ", ".join(column.name for column in table.columns)
        lines.append(f"Table {table_name}: columns=[{columns}]")
    return "\n".join(lines)


class RuleBasedRouteDecider:
    def decide(
        self,
        question: str,
        schema: SchemaGraph,
        retrieval_context: RetrievalContext | None = None,
    ) -> RoutingDecision:
        lowered = question.lower()
        relevant_tables = _rank_tables(retrieval_context)
        if any(token in lowered for token in [" except ", " intersect ", " not in ", " exists ", " but not ", " without "]):
            return RoutingDecision(
                route="pipeline",
                reason="Detected explicit nested or set-operation language.",
                confidence=0.85,
                relevant_tables=relevant_tables,
            )
        if len(relevant_tables) >= 2:
            return RoutingDecision(
                route="pipeline",
                reason="Multiple relevant tables were retrieved, so join-aware planning is safer.",
                confidence=0.75,
                relevant_tables=relevant_tables,
            )
        if any(token in lowered for token in ["both", "each", "for each", "at least", "more than", "less than average"]):
            return RoutingDecision(
                route="pipeline",
                reason="The question suggests grouping, comparison, or multi-step reasoning.",
                confidence=0.70,
                relevant_tables=relevant_tables,
            )
        return RoutingDecision(
            route="direct",
            reason="The question looks like a single-table or lightweight aggregation/ranking task.",
            confidence=0.70,
            relevant_tables=relevant_tables,
        )


class LLMRouteDecider(RuleBasedRouteDecider):
    def __init__(self, client: OpenAICompatibleClient, model: str) -> None:
        self.client = client
        self.model = model
        self.fallback = RuleBasedRouteDecider()

    def decide(
        self,
        question: str,
        schema: SchemaGraph,
        retrieval_context: RetrievalContext | None = None,
    ) -> RoutingDecision:
        fallback = self.fallback.decide(question, schema, retrieval_context)
        relevant_tables = _rank_tables(retrieval_context)[:5]
        schema_summary = render_selected_schema_summary(schema, relevant_tables, max_tables=4)
        system = (
            "You are a routing agent for Text-to-SQL. "
            "Decide whether the SQL can be generated directly from the natural-language question with a light schema view, "
            "or whether it should go through the full planning pipeline. "
            "Return only one JSON object with exactly these keys: route, reason, confidence, relevant_tables."
        )
        user = (
            f"Question:\n{question}\n\n"
            f"Relevant schema summary:\n{schema_summary}\n\n"
            f"Retrieved candidate tables:\n{relevant_tables}\n\n"
            "Example output:\n"
            "{\n"
            '  "route": "direct",\n'
            '  "reason": "Single-table aggregation with no nested logic is enough for direct SQL generation.",\n'
            '  "confidence": 0.86,\n'
            '  "relevant_tables": ["singer"]\n'
            "}\n\n"
            "Routing rules:\n"
            "- Choose direct for single-table selection, filtering, aggregation, or simple ORDER BY/LIMIT questions\n"
            "- Choose pipeline when the question likely needs joins, nested subqueries, set operations, EXISTS/NOT IN, or complex grouping semantics\n"
            "- route must be either direct or pipeline\n"
            "- relevant_tables must be exact table names from the schema\n"
            "- Keep the reason short and factual"
        )
        try:
            payload, raw_response = self.client.chat_json_with_raw(
                model=self.model,
                system=system,
                user=user,
                max_tokens=600,
            )
            route = str(payload.get("route", fallback.route)).strip().lower()
            if route not in {"direct", "pipeline"}:
                route = fallback.route
            return RoutingDecision(
                route=route,
                reason=str(payload.get("reason", fallback.reason)).strip() or fallback.reason,
                confidence=float(payload.get("confidence", fallback.confidence)),
                relevant_tables=[
                    str(item) for item in payload.get("relevant_tables", fallback.relevant_tables)
                    if isinstance(item, str) and item in schema.tables
                ] or fallback.relevant_tables,
                llm_raw_response=raw_response,
            )
        except Exception:
            return fallback


class DirectSQLGenerator:
    def __init__(self, client: OpenAICompatibleClient, model: str) -> None:
        self.client = client
        self.model = model

    def generate(
        self,
        question: str,
        schema: SchemaGraph,
        relevant_tables: list[str],
    ) -> SQLCandidate:
        schema_summary = render_selected_schema_summary(schema, relevant_tables, max_tables=3)
        system = (
            "You generate one SQLite SQL query directly from a natural-language question for simple Spider-style tasks. "
            "Return only the SQL query text. Do not return JSON. Do not explain anything."
        )
        user = (
            f"Question:\n{question}\n\n"
            f"Relevant schema summary:\n{schema_summary}\n\n"
            "Example output:\n"
            "SELECT COUNT(*) FROM singer\n\n"
            "Rules:\n"
            "- Output exactly one executable SQLite SELECT query\n"
            "- Use only tables and columns shown in the relevant schema summary\n"
            "- Prefer direct SQL for single-table filtering, aggregation, or simple ORDER BY/LIMIT tasks\n"
            "- Do not invent extra joins or nested subqueries unless they are clearly required"
        )
        raw_response = self.client.chat(
            model=self.model,
            system=system,
            user=user,
            max_tokens=2000,
        )
        sql = raw_response.strip()
        if sql.startswith("```"):
            lines = sql.splitlines()
            if len(lines) >= 3:
                sql = "\n".join(lines[1:-1]).strip()
        if sql.endswith(";"):
            sql = sql[:-1].strip()
        return SQLCandidate(
            sql=sql,
            rationale="Generated through the direct routing path.",
            llm_raw_response=raw_response,
        )
