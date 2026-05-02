from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .models import ColumnInfo, ForeignKeyInfo, SchemaGraph, TableInfo


@dataclass
class SpiderSample:
    db_id: str
    question: str
    query: str | None = None


class SpiderSchemaIndex:
    def __init__(self, tables_path: str) -> None:
        self.tables_path = Path(tables_path)
        self.schemas = self._load_tables()

    def get_schema(self, db_id: str) -> SchemaGraph:
        return self.schemas[db_id]

    def available_databases(self) -> list[str]:
        return sorted(self.schemas.keys())

    def _load_tables(self) -> dict[str, SchemaGraph]:
        with self.tables_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)

        output: dict[str, SchemaGraph] = {}
        for entry in payload:
            graph = SchemaGraph()
            table_names = entry["table_names_original"]
            column_names = entry["column_names_original"]
            column_types = entry["column_types"]
            primary_keys = set(entry["primary_keys"])

            for table_name in table_names:
                graph.tables[table_name] = TableInfo(name=table_name)
                graph.adjacency.setdefault(table_name, set())

            for idx, ((table_idx, column_name), column_type) in enumerate(zip(column_names, column_types)):
                if table_idx == -1:
                    continue
                table_name = table_names[table_idx]
                column = ColumnInfo(
                    table=table_name,
                    name=column_name,
                    data_type=column_type,
                    primary_key=idx in primary_keys,
                )
                graph.tables[table_name].columns.append(column)
                if column.primary_key:
                    graph.tables[table_name].primary_keys.append(column_name)

            for source_idx, target_idx in entry["foreign_keys"]:
                source_table_idx, source_column = column_names[source_idx]
                target_table_idx, target_column = column_names[target_idx]
                source_table = table_names[source_table_idx]
                target_table = table_names[target_table_idx]
                fk = ForeignKeyInfo(
                    source_table=source_table,
                    source_column=source_column,
                    target_table=target_table,
                    target_column=target_column,
                )
                graph.foreign_keys.append(fk)
                graph.tables[source_table].foreign_keys.append(fk)
                graph.adjacency.setdefault(source_table, set()).add(target_table)
                graph.adjacency.setdefault(target_table, set()).add(source_table)

            output[entry["db_id"]] = graph
        return output


def load_spider_samples(dataset_path: str, limit: int | None = None) -> list[SpiderSample]:
    dataset_file = Path(dataset_path)
    with dataset_file.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    samples = [
        SpiderSample(
            db_id=item["db_id"],
            question=item["question"],
            query=item.get("query"),
        )
        for item in payload
    ]
    if limit is not None:
        return samples[:limit]
    return samples


def resolve_spider_db_path(database_root: str, db_id: str) -> Path:
    root = Path(database_root)
    direct = root / db_id / f"{db_id}.sqlite"
    if direct.exists():
        return direct
    matches = list(root.rglob(f"{db_id}.sqlite"))
    if matches:
        return matches[0]
    raise FileNotFoundError(f"Could not locate SQLite database for db_id={db_id} under {database_root}")
