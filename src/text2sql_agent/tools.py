from __future__ import annotations

import re

from .db_interface import SQLiteInterface
from .models import QueryPlan, SchemaGraph
from .schema_graph import SchemaGraphBuilder


class AgentTools:
    def __init__(self, schema: SchemaGraph, db: SQLiteInterface | None = None) -> None:
        self.schema = schema
        self.db = db

    def list_tables(self) -> list[str]:
        return sorted(self.schema.tables.keys())

    def describe_table(self, table_name: str) -> dict[str, object]:
        table = self.schema.tables[table_name]
        return {
            "table": table_name,
            "columns": [column.name for column in table.columns],
            "primary_keys": table.primary_keys,
            "foreign_keys": [
                f"{fk.source_table}.{fk.source_column} = {fk.target_table}.{fk.target_column}"
                for fk in table.foreign_keys
            ],
        }

    def find_join_path(self, left_table: str, right_table: str) -> list[str]:
        return SchemaGraphBuilder.find_join_path(self.schema, left_table, right_table)

    def sample_values(self, table_name: str, column_name: str, limit: int = 5) -> list[object]:
        if self.db is None:
            return []
        return self.db.sample_values(table_name, column_name, limit=limit)

    def search_value(self, keyword: str, limit: int = 10) -> list[dict[str, object]]:
        if self.db is None:
            return []
        return self.db.search_value(keyword, limit=limit)

    def validate_sql(self, sql: str) -> dict[str, object]:
        issues: list[str] = []
        normalized = " ".join(sql.strip().split())
        lowered = normalized.lower()
        if not lowered.startswith("select "):
            issues.append("SQL should start with SELECT for the current read-only agent.")
        referenced_tables = self.extract_referenced_tables(sql)
        missing_tables = [table for table in referenced_tables if table not in self.schema.tables]
        if missing_tables:
            issues.append(f"Unknown tables referenced: {', '.join(sorted(set(missing_tables)))}")
        return {
            "normalized_sql": normalized,
            "referenced_tables": referenced_tables,
            "ok": not issues,
            "issues": issues,
        }

    @staticmethod
    def extract_referenced_tables(sql: str) -> list[str]:
        matches = re.findall(r"\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*)", sql, flags=re.IGNORECASE)
        return matches

    @staticmethod
    def record_react_step(
        plan: QueryPlan,
        thought: str,
        action: str,
        result: object,
        *,
        status: str = "success",
        failure_reason: str | None = None,
    ) -> None:
        plan.react_trace.append(
            {
                "thought": thought,
                "action": action,
                "status": status,
                "result": result,
                "failure_reason": failure_reason,
            }
        )
