from __future__ import annotations

import re

from .llm import (
    OpenAICompatibleClient,
    render_allowed_schema_objects,
    render_foreign_key_catalog,
    render_schema_summary,
)
from .models import QueryPlan, SQLCandidate, SchemaGraph


class SQLGenerator:
    """Generates a simple SQL draft from a structured plan.

    This is intentionally conservative. It defines the interface that a later
    LLM-backed generator can implement without changing the agent loop.
    """

    def generate(self, plan: QueryPlan, schema: SchemaGraph) -> SQLCandidate:
        table = plan.selected_tables[0]
        table_info = schema.tables[table]

        if plan.selected_columns:
            select_clause = ", ".join(plan.selected_columns)
        else:
            preferred = table_info.primary_keys[:1] or [table_info.columns[0].name]
            select_clause = ", ".join(f"{table}.{name}" for name in preferred)

        from_clause = f"FROM {table}"
        if len(plan.join_path) >= 2:
            from_clause = self._build_join_clause(plan.join_path, schema)
        where_parts = []
        for value in plan.filters:
            literal = value.strip("'")
            grounded = self._match_grounded_filter(literal, plan.grounded_filters_data)
            if grounded is not None:
                target_table = grounded["table"]
                target_column = grounded["column"]
                if literal.isdigit():
                    where_parts.append(f"{target_table}.{target_column} = {literal}")
                else:
                    where_parts.append(f"{target_table}.{target_column} = '{literal}'")
                continue
            candidate_column = self._pick_filter_column(table_info, plan.selected_columns)
            if candidate_column is not None:
                if literal.isdigit():
                    where_parts.append(f"{table}.{candidate_column} = {literal}")
                else:
                    where_parts.append(f"{table}.{candidate_column} = '{literal}'")

        sql = f"SELECT {select_clause} {from_clause}"
        if where_parts:
            sql += " WHERE " + " AND ".join(where_parts)
        if plan.aggregation == "auto":
            sql = f"SELECT COUNT(*) {from_clause}"
            if where_parts:
                sql += " WHERE " + " AND ".join(where_parts)
        if plan.group_by:
            sql += " GROUP BY " + ", ".join(plan.group_by)
        if plan.having:
            sql += " HAVING " + " AND ".join(plan.having)
        if plan.order_by:
            order_target = plan.ordering_target or select_clause.split(",")[0].strip()
            order_direction = (plan.ordering_direction or "DESC").upper()
            sql += f" ORDER BY {order_target} {order_direction}"
        if plan.limit_value is not None:
            sql += f" LIMIT {plan.limit_value}"

        sql = self._apply_spider_style_normalization(sql, plan)

        rationale = "Generated from rule-based query plan. Replace this module with an LLM for richer SQL synthesis."
        return SQLCandidate(sql=sql, rationale=rationale)

    @staticmethod
    def _match_grounded_filter(literal: str, grounded_filters: list[dict[str, str]]) -> dict[str, str] | None:
        for item in grounded_filters:
            if item.get("value", "").strip("'") == literal:
                return item
        return None

    @staticmethod
    def _pick_filter_column(table_info, selected_columns: list[str]) -> str | None:
        if selected_columns:
            selected_table_columns = [item.split(".", 1)[1] for item in selected_columns if "." in item]
            for column in table_info.columns:
                if column.name in selected_table_columns:
                    continue
                if column.name.lower() in {"id"}:
                    continue
                return column.name
        for column in table_info.columns:
            if column.name.lower() in {"id"}:
                continue
            return column.name
        return None

    @staticmethod
    def _build_join_clause(join_path: list[str], schema: SchemaGraph) -> str:
        from_clause = f"FROM {join_path[0]}"
        for index in range(1, len(join_path)):
            left = join_path[index - 1]
            right = join_path[index]
            join_condition = SQLGenerator._find_join_condition(left, right, schema)
            if join_condition is None:
                from_clause += f" JOIN {right}"
            else:
                from_clause += f" JOIN {right} ON {join_condition}"
        return from_clause

    @staticmethod
    def _find_join_condition(left: str, right: str, schema: SchemaGraph) -> str | None:
        for fk in schema.foreign_keys:
            if fk.source_table == left and fk.target_table == right:
                return f"{fk.source_table}.{fk.source_column} = {fk.target_table}.{fk.target_column}"
            if fk.source_table == right and fk.target_table == left:
                return f"{fk.source_table}.{fk.source_column} = {fk.target_table}.{fk.target_column}"
        return None

    @staticmethod
    def _apply_spider_style_normalization(sql: str, plan: QueryPlan) -> str:
        lowered_question = plan.question.lower()
        if any(token in lowered_question for token in ["how many", "total number", "number of"]):
            sql = re.sub(
                r"select\s+count\s*\(\s*[^)]+\s*\)",
                "SELECT COUNT(*)",
                sql,
                flags=re.IGNORECASE,
            )

        sql = re.sub(
            r"\s+AS\s+[A-Za-z_][A-Za-z0-9_]*",
            "",
            sql,
            flags=re.IGNORECASE,
        )
        return sql


class LLMSQLGenerator(SQLGenerator):
    def __init__(self, client: OpenAICompatibleClient, model: str) -> None:
        self.client = client
        self.model = model

    def generate(self, plan: QueryPlan, schema: SchemaGraph) -> SQLCandidate:
        fallback = super().generate(plan, schema)
        system = (
            "You generate one SQLite SQL query for a Spider-style Text-to-SQL task. "
            "Return only one JSON object with exactly these keys: sql and rationale."
        )
        complexity_label = plan.complexity_label or "EASY"
        sub_questions = plan.sub_questions or []
        user = (
            f"Question:\n{plan.question}\n\n"
            f"Complexity label:\n{complexity_label}\n\n"
            f"Sub-questions:\n{sub_questions}\n\n"
            f"Plan:\n{plan}\n\n"
            f"Schema summary:\n{render_schema_summary(schema, max_tables=8)}\n\n"
            f"Allowed schema objects:\n{render_allowed_schema_objects(schema)}\n\n"
            f"Foreign keys:\n{render_foreign_key_catalog(schema)}\n\n"
            f"Fallback SQL:\n{fallback.sql}\n\n"
            "Example output:\n"
            "{\n"
            '  "sql": "SELECT AVG(singer.Age), MIN(singer.Age), MAX(singer.Age) FROM singer WHERE singer.Country = \'France\'",\n'
            '  "rationale": "Single-table aggregate with one grounded country filter."\n'
            "}\n\n"
            "Rules:\n"
            "- Use only tables and columns from the schema\n"
            "- Output exactly one executable SQLite SELECT query; no explanations, no markdown, no multiple candidates\n"
            "- Respect the plan's selected_tables, selected_columns, grounded_filters_data, aggregation, order_by, ordering_target, ordering_direction, limit_value, nested_strategy, and join_path\n"
            "- When a join is needed, follow the foreign keys or the join_path implied by the plan\n"
            "- Prefer explicit table-qualified column references when there is any ambiguity\n"
            "- Do not invent aliases unless they simplify a real join and remain consistent\n"
            "- If complexity label is EASY, directly synthesize the SQL without unnecessary joins or nested logic\n"
            "- If complexity label is NON-NESTED, first internally form an intermediate representation and then produce the final SQL\n"
            "- If complexity label is NESTED, use the sub-question as the intermediate reasoning target and produce a valid nested SQL or set-operation SQL\n"
            "- Keep the SQL semantically close to the fallback SQL when uncertain, but fix obvious structural issues"
        )
        try:
            payload, raw_response = self.client.chat_json_with_raw(
                model=self.model,
                system=system,
                user=user,
                max_tokens=2000,
            )
            sql = str(payload.get("sql", fallback.sql)).strip()
            rationale = str(payload.get("rationale", "LLM SQL generation applied.")).strip()
            if not sql:
                return fallback
            sql = self._apply_spider_style_normalization(sql, plan)
            return SQLCandidate(sql=sql, rationale=rationale, llm_raw_response=raw_response)
        except Exception:
            return fallback
