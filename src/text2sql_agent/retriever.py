from __future__ import annotations

import re
from collections import defaultdict

from .db_interface import SQLiteInterface
from .models import RetrievalContext, RetrievalHit, SchemaGraph


class SchemaValueRetriever:
    """A lightweight retrieval pool for schema and value grounding.

    V1 uses lexical overlap instead of embeddings so it works in the current
    local environment without additional dependencies.
    """

    def __init__(self, schema: SchemaGraph, db: SQLiteInterface | None = None) -> None:
        self.schema = schema
        self.db = db
        self.schema_documents = self._build_schema_documents()

    def retrieve(self, question: str, *, top_k: int = 8) -> RetrievalContext:
        schema_hits = self._retrieve_schema(question, top_k=top_k)
        value_hits = self._retrieve_values(question, top_k=max(3, top_k // 2))
        return RetrievalContext(
            question=question,
            schema_hits=schema_hits,
            value_hits=value_hits,
        )

    def rank_tables(self, context: RetrievalContext, *, top_k: int = 3) -> list[str]:
        scores: dict[str, float] = defaultdict(float)
        for hit in context.schema_hits + context.value_hits:
            if hit.table:
                scores[hit.table] += hit.score
        ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        return [table for table, _ in ordered[:top_k]]

    def rank_columns(self, context: RetrievalContext, *, top_k: int = 6) -> list[str]:
        scores: dict[str, float] = defaultdict(float)
        for hit in context.schema_hits + context.value_hits:
            if hit.table and hit.column:
                scores[f"{hit.table}.{hit.column}"] += hit.score
        ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        return [column for column, _ in ordered[:top_k]]

    def extract_grounded_filters(self, context: RetrievalContext) -> list[dict[str, str]]:
        grounded = []
        seen = set()
        for hit in context.value_hits:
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
                    "source": "value_pool",
                }
            )
        return grounded

    def _build_schema_documents(self) -> list[dict[str, str]]:
        documents: list[dict[str, str]] = []
        for table_name, table in self.schema.tables.items():
            table_text = f"table {table_name} columns " + " ".join(column.name for column in table.columns)
            documents.append(
                {
                    "item_id": f"table:{table_name}",
                    "item_type": "table",
                    "table": table_name,
                    "column": "",
                    "text": table_text,
                }
            )
            for column in table.columns:
                column_text = (
                    f"column {column.name} in table {table_name} "
                    f"type {column.data_type} qualified {table_name}.{column.name}"
                )
                documents.append(
                    {
                        "item_id": f"column:{table_name}.{column.name}",
                        "item_type": "column",
                        "table": table_name,
                        "column": column.name,
                        "text": column_text,
                    }
                )
            for fk in table.foreign_keys:
                fk_text = (
                    f"foreign key {fk.source_table}.{fk.source_column} joins "
                    f"{fk.target_table}.{fk.target_column}"
                )
                documents.append(
                    {
                        "item_id": (
                            f"fk:{fk.source_table}.{fk.source_column}="
                            f"{fk.target_table}.{fk.target_column}"
                        ),
                        "item_type": "foreign_key",
                        "table": table_name,
                        "column": fk.source_column,
                        "text": fk_text,
                    }
                )
        return documents

    def _retrieve_schema(self, question: str, *, top_k: int) -> list[RetrievalHit]:
        query_terms = self._tokenize(question)
        hits: list[RetrievalHit] = []
        for doc in self.schema_documents:
            doc_terms = self._tokenize(doc["text"])
            overlap = len(query_terms & doc_terms)
            if overlap <= 0:
                continue
            bonus = 0.0
            if doc["item_type"] == "column":
                bonus += 0.2
            if doc["item_type"] == "foreign_key" and any(token in doc["text"] for token in ("join", "between")):
                bonus += 0.1
            score = float(overlap) + bonus
            hits.append(
                RetrievalHit(
                    item_id=doc["item_id"],
                    item_type=doc["item_type"],
                    table=doc["table"] or None,
                    column=doc["column"] or None,
                    text=doc["text"],
                    score=score,
                )
            )
        hits.sort(key=lambda hit: (-hit.score, hit.item_id))
        return hits[:top_k]

    def _retrieve_values(self, question: str, *, top_k: int) -> list[RetrievalHit]:
        if self.db is None:
            return []
        literals = re.findall(r"'([^']*)'|\b\d+\b", question)
        normalized_literals = []
        for literal in literals:
            if isinstance(literal, tuple):
                literal = next((part for part in literal if part), "")
            if literal:
                normalized_literals.append(str(literal))
        hits: list[RetrievalHit] = []
        for literal in normalized_literals:
            matches = self.db.search_value(literal, limit=top_k)
            for match in matches:
                values = match.get("values", [])
                score = 3.0 if values else 0.0
                hits.append(
                    RetrievalHit(
                        item_id=f"value:{match['table']}.{match['column']}={literal}",
                        item_type="value",
                        table=match["table"],
                        column=match["column"],
                        text=f"value {literal} in {match['table']}.{match['column']}",
                        score=score,
                        metadata={
                            "matched_value": literal,
                            "sample_values": values,
                        },
                    )
                )
        hits.sort(key=lambda hit: (-hit.score, hit.item_id))
        return hits[:top_k]

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        return {token for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+", text.lower()) if token}
