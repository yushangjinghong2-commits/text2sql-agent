from __future__ import annotations

import re

from .llm import (
    OpenAICompatibleClient,
    render_allowed_schema_objects,
    render_foreign_key_catalog,
    render_grounding_hints,
    render_retrieval_summary,
    render_schema_summary,
)
from .models import QuestionDecomposition, RetrievalContext, SchemaGraph


class RuleBasedDecomposer:
    """A placeholder decomposer that can later be replaced by an LLM."""

    def decompose(
        self,
        question: str,
        schema: SchemaGraph,
        retrieval_context: RetrievalContext | None = None,
    ) -> QuestionDecomposition:
        lowered = question.lower()
        tables = []
        columns = []
        notes = []

        for table_name, table in schema.tables.items():
            if table_name.lower() in lowered:
                tables.append(table_name)
            for column in table.columns:
                qualified = f"{table_name}.{column.name}"
                if column.name.lower() in lowered or qualified.lower() in lowered:
                    columns.append(qualified)

        requires_aggregation = any(
            token in lowered for token in ["count", "sum", "avg", "average", "max", "min", "total"]
        )
        requires_ordering = any(token in lowered for token in ["order", "sort", "highest", "lowest", "top"])
        requires_nested = any(token in lowered for token in ["not in", "except", "exists", "average", "greater than average"])

        values = re.findall(r"'[^']*'|\b\d+\b", question)
        if values:
            notes.append(f"Detected literal values: {', '.join(values)}")

        grounded_filters = []
        if retrieval_context is not None:
            grounded_filters = self._extract_grounded_filters(retrieval_context)
            if grounded_filters:
                notes.append(
                    "Grounded literal values from retrieval pool: "
                    + ", ".join(f"{item['table']}.{item['column']}={item['value']}" for item in grounded_filters)
                )
            for table in self._rank_tables(retrieval_context):
                if table not in tables:
                    tables.append(table)
            for column in self._rank_columns(retrieval_context):
                if column not in columns:
                    columns.append(column)

        if not tables:
            notes.append("No table names were matched directly; later retrieval should infer candidates.")
        if not columns:
            notes.append("No column names were matched directly; later retrieval should rank candidate columns.")

        return QuestionDecomposition(
            raw_question=question,
            intent="text_to_sql",
            candidate_tables=tables,
            candidate_columns=columns,
            filters=values,
            grounded_filters=grounded_filters,
            requires_aggregation=requires_aggregation,
            requires_ordering=requires_ordering,
            requires_nested=requires_nested,
            notes=notes,
        )

    @staticmethod
    def _rank_tables(retrieval_context: RetrievalContext) -> list[str]:
        ordered = []
        for hit in retrieval_context.schema_hits + retrieval_context.value_hits:
            if hit.table and hit.table not in ordered:
                ordered.append(hit.table)
        return ordered

    @staticmethod
    def _rank_columns(retrieval_context: RetrievalContext) -> list[str]:
        ordered = []
        for hit in retrieval_context.schema_hits + retrieval_context.value_hits:
            if hit.table and hit.column:
                qualified = f"{hit.table}.{hit.column}"
                if qualified not in ordered:
                    ordered.append(qualified)
        return ordered

    @staticmethod
    def _extract_grounded_filters(retrieval_context: RetrievalContext) -> list[dict[str, str]]:
        grounded = []
        seen = set()
        for hit in retrieval_context.value_hits:
            if not hit.table or not hit.column:
                continue
            value = str(hit.metadata.get("matched_value", "")).strip()
            if not value:
                continue
            key = (hit.table, hit.column, value)
            if key in seen:
                continue
            seen.add(key)
            grounded.append(
                {
                    "table": hit.table,
                    "column": hit.column,
                    "value": value,
                }
            )
        return grounded


class LLMDecomposer:
    def __init__(self, client: OpenAICompatibleClient, model: str, fallback: RuleBasedDecomposer | None = None) -> None:
        self.client = client
        self.model = model
        self.fallback = fallback or RuleBasedDecomposer()

    def decompose(
        self,
        question: str,
        schema: SchemaGraph,
        retrieval_context: RetrievalContext | None = None,
    ) -> QuestionDecomposition:
        fallback = self.fallback.decompose(question, schema, retrieval_context=retrieval_context)
        system = (
            "You decompose Text-to-SQL questions for Spider-style SQLite databases. "
            "Your job is not to write SQL. Your job is to identify likely tables, columns, literals, and structural needs. "
            "Return only one JSON object with exactly these keys: "
            "intent, candidate_tables, candidate_columns, filters, "
            "requires_aggregation, requires_ordering, requires_nested."
        )
        user = (
            f"Question:\n{question}\n\n"
            f"Schema summary:\n{render_schema_summary(schema, max_tables=8)}\n\n"
            f"Allowed schema objects:\n{render_allowed_schema_objects(schema)}\n\n"
            f"Foreign keys:\n{render_foreign_key_catalog(schema)}\n\n"
            f"Retrieval context:\n{render_retrieval_summary(retrieval_context)}\n\n"
            f"Value grounding hints:\n{render_grounding_hints(retrieval_context)}\n\n"
            f"Fallback heuristic result:\n{fallback}\n\n"
            "Example output:\n"
            "{\n"
            '  "intent": "text_to_sql",\n'
            '  "candidate_tables": ["singer"],\n'
            '  "candidate_columns": ["singer.Age", "singer.Country"],\n'
            '  "filters": ["France"],\n'
            '  "requires_aggregation": true,\n'
            '  "requires_ordering": false,\n'
            '  "requires_nested": false\n'
            "}\n\n"
            "Rules:\n"
            "- candidate_tables must contain only exact table names from the schema\n"
            "- candidate_columns must contain only exact fully-qualified table.column names from the schema\n"
            "- Do not invent aliases, hidden columns, or normalized names\n"
            "- filters must preserve literal values from the question exactly when possible\n"
            "- requires_nested should be true for set operations, subqueries, NOT IN, EXISTS, or comparison to aggregate subqueries\n"
            "- If uncertain, keep the fallback values instead of guessing\n"
            "- Return compact output and do not include explanations"
        )
        try:
            payload, raw_response = self.client.chat_json_with_raw(
                model=self.model,
                system=system,
                user=user,
                max_tokens=2000,
            )
            return QuestionDecomposition(
                raw_question=question,
                intent=str(payload.get("intent", fallback.intent)),
                llm_raw_response=raw_response,
                candidate_tables=self._safe_list_of_str(payload.get("candidate_tables"), fallback.candidate_tables),
                candidate_columns=self._safe_list_of_str(payload.get("candidate_columns"), fallback.candidate_columns),
                filters=self._safe_list_of_str(payload.get("filters"), fallback.filters),
                grounded_filters=fallback.grounded_filters,
                requires_aggregation=bool(payload.get("requires_aggregation", fallback.requires_aggregation)),
                requires_ordering=bool(payload.get("requires_ordering", fallback.requires_ordering)),
                requires_nested=bool(payload.get("requires_nested", fallback.requires_nested)),
                notes=fallback.notes + ["LLM decomposition applied."],
            )
        except Exception as exc:
            fallback.notes.append(f"LLM decomposition fallback: {exc}")
            return fallback

    @staticmethod
    def _safe_list_of_str(value: object, default: list[str]) -> list[str]:
        if not isinstance(value, list):
            return default
        return [str(item) for item in value]

    @staticmethod
    def _safe_grounded_filters(value: object, default: list[dict[str, str]]) -> list[dict[str, str]]:
        if not isinstance(value, list):
            return default
        grounded = []
        for item in value:
            if not isinstance(item, dict):
                continue
            table = str(item.get("table", "")).strip()
            column = str(item.get("column", "")).strip()
            literal = str(item.get("value", "")).strip()
            if table and column and literal:
                grounded.append({"table": table, "column": column, "value": literal})
        return grounded or default
