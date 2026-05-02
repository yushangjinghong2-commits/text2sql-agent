from __future__ import annotations

from .llm import (
    OpenAICompatibleClient,
    render_allowed_schema_objects,
    render_foreign_key_catalog,
    render_schema_summary,
)
from .models import ExecutionResult, QueryPlan, RepairAttempt, SQLCandidate, SchemaGraph


class RuleBasedRepairer:
    """A minimal execution-feedback repair stage.

    This is intentionally simple. It establishes the interface for future
    LLM-based repair using database errors and planner context.
    """

    def repair(
        self,
        candidate: SQLCandidate,
        result: ExecutionResult,
        plan: QueryPlan,
        schema: SchemaGraph,
    ) -> RepairAttempt | None:
        if result.ok or result.error is None:
            return None

        lowered = result.error.lower()

        if "no such column" in lowered and plan.selected_tables:
            fallback_table = plan.selected_tables[0]
            fallback_columns = [column.name for column in schema.tables[fallback_table].columns[:3]]
            repaired_sql = f"SELECT {', '.join(f'{fallback_table}.{col}' for col in fallback_columns)} FROM {fallback_table}"
            return RepairAttempt(
                original_sql=candidate.sql,
                repaired_sql=repaired_sql,
                reason="Column resolution failed; falling back to existing columns from the primary table.",
            )

        if "ambiguous column name" in lowered:
            repaired_sql = candidate.sql.replace("SELECT ", "SELECT DISTINCT ", 1)
            return RepairAttempt(
                original_sql=candidate.sql,
                repaired_sql=repaired_sql,
                reason="Ambiguous projection detected; retrying with a more conservative distinct projection.",
            )

        if "syntax error" in lowered and not candidate.sql.rstrip().endswith(";"):
            repaired_sql = candidate.sql.rstrip() + ";"
            return RepairAttempt(
                original_sql=candidate.sql,
                repaired_sql=repaired_sql,
                reason="SQLite syntax failure; retrying with normalized statement termination.",
            )

        return None


class LLMRepairer(RuleBasedRepairer):
    def __init__(self, client: OpenAICompatibleClient, model: str) -> None:
        self.client = client
        self.model = model

    def repair(
        self,
        candidate: SQLCandidate,
        result: ExecutionResult,
        plan: QueryPlan,
        schema: SchemaGraph,
    ) -> RepairAttempt | None:
        fallback = super().repair(candidate, result, plan, schema)
        if result.ok or result.error is None:
            return None
        system = (
            "You repair failed SQLite SQL for Spider-style Text-to-SQL tasks. "
            "Return only one JSON object with exactly these keys: repaired_sql and reason."
        )
        user = (
            f"Question:\n{plan.question}\n\n"
            f"Plan:\n{plan}\n\n"
            f"Schema summary:\n{render_schema_summary(schema)}\n\n"
            f"Allowed schema objects:\n{render_allowed_schema_objects(schema)}\n\n"
            f"Foreign keys:\n{render_foreign_key_catalog(schema)}\n\n"
            f"Failed SQL:\n{candidate.sql}\n\n"
            f"SQLite error:\n{result.error}\n\n"
            f"Fallback repair:\n{fallback.repaired_sql if fallback else '<none>'}\n\n"
            "Example output:\n"
            "{\n"
            '  "repaired_sql": "SELECT singer.Name, singer.Country FROM singer",\n'
            '  "reason": "Replaced an invalid column reference with schema-valid columns from the primary table."\n'
            "}\n\n"
            "Rules:\n"
            "- Output exactly one repaired SQLite SELECT query\n"
            "- Use only schema-valid tables and columns\n"
            "- Preserve the original question intent and use the plan as the primary constraint\n"
            "- Fix the smallest number of things necessary to make the query valid and closer to the intended semantics\n"
            "- Use database values that are explicitly mentioned in the question\n"
            "- Pay attention to join columns using the foreign keys\n"
            "- Pay attention to select columns, group by columns, and ordering columns\n"
            "- Only change GROUP BY when necessary and avoid redundant grouping columns\n"
            "- If no better fix is available, use the fallback repair"
        )
        try:
            payload, raw_response = self.client.chat_json_with_raw(
                model=self.model,
                system=system,
                user=user,
                max_tokens=2000,
            )
            repaired_sql = str(payload.get("repaired_sql", "")).strip()
            reason = str(payload.get("reason", "LLM repair applied.")).strip()
            if repaired_sql:
                return RepairAttempt(
                    original_sql=candidate.sql,
                    repaired_sql=repaired_sql,
                    reason=reason,
                    llm_raw_response=raw_response,
                )
        except Exception:
            pass
        return fallback
