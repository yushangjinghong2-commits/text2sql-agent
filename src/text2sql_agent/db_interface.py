from __future__ import annotations

import sqlite3
from pathlib import Path

from .models import ColumnInfo, ExecutionResult, ForeignKeyInfo, TableInfo


class SQLiteInterface:
    def __init__(self, db_path: str) -> None:
        self.db_path = Path(db_path)
        self.conn: sqlite3.Connection | None = None

    def connect(self) -> None:
        self.conn = sqlite3.connect(self.db_path)

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def list_tables(self) -> list[str]:
        rows = self._fetchall(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        return [row[0] for row in rows]

    def get_table_info(self, table_name: str) -> TableInfo:
        pragma_rows = self._fetchall(f"PRAGMA table_info('{table_name}')")
        fk_rows = self._fetchall(f"PRAGMA foreign_key_list('{table_name}')")

        columns = [
            ColumnInfo(
                table=table_name,
                name=row[1],
                data_type=row[2],
                not_null=bool(row[3]),
                primary_key=bool(row[5]),
            )
            for row in pragma_rows
        ]
        primary_keys = [column.name for column in columns if column.primary_key]
        foreign_keys = [
            ForeignKeyInfo(
                source_table=table_name,
                source_column=row[3],
                target_table=row[2],
                target_column=row[4],
            )
            for row in fk_rows
        ]
        return TableInfo(
            name=table_name,
            columns=columns,
            primary_keys=primary_keys,
            foreign_keys=foreign_keys,
        )

    def execute(self, sql: str) -> ExecutionResult:
        try:
            rows, columns = self._fetchall_with_columns(sql)
            return ExecutionResult(ok=True, sql=sql, rows=rows, columns=columns)
        except sqlite3.Error as exc:
            return ExecutionResult(ok=False, sql=sql, error=str(exc))

    def sample_values(self, table_name: str, column_name: str, limit: int = 5) -> list[object]:
        sql = f"SELECT DISTINCT {self._quote_identifier(column_name)} FROM {self._quote_identifier(table_name)} WHERE {self._quote_identifier(column_name)} IS NOT NULL LIMIT {int(limit)}"
        rows = self._fetchall(sql)
        return [row[0] for row in rows]

    def search_value(self, keyword: str, limit: int = 10) -> list[dict[str, object]]:
        matches: list[dict[str, object]] = []
        for table_name in self.list_tables():
            table = self.get_table_info(table_name)
            for column in table.columns:
                if column.data_type and column.data_type.lower() not in {"text", "varchar", "char", "clob"}:
                    continue
                try:
                    sql = (
                        f"SELECT DISTINCT {self._quote_identifier(column.name)} "
                        f"FROM {self._quote_identifier(table_name)} "
                        f"WHERE CAST({self._quote_identifier(column.name)} AS TEXT) LIKE ? LIMIT {int(limit)}"
                    )
                    rows = self._fetchall_with_params(sql, (f"%{keyword}%",))
                except sqlite3.Error:
                    continue
                if rows:
                    matches.append(
                        {
                            "table": table_name,
                            "column": column.name,
                            "values": [row[0] for row in rows[:limit]],
                        }
                    )
        return matches[:limit]

    def _fetchall(self, sql: str) -> list[tuple]:
        if self.conn is None:
            raise RuntimeError("Database is not connected")
        cursor = self.conn.cursor()
        cursor.execute(sql)
        return cursor.fetchall()

    def _fetchall_with_columns(self, sql: str) -> tuple[list[tuple], list[str]]:
        if self.conn is None:
            raise RuntimeError("Database is not connected")
        cursor = self.conn.cursor()
        cursor.execute(sql)
        rows = cursor.fetchall()
        columns = [description[0] for description in cursor.description or []]
        return rows, columns

    def _fetchall_with_params(self, sql: str, params: tuple[object, ...]) -> list[tuple]:
        if self.conn is None:
            raise RuntimeError("Database is not connected")
        cursor = self.conn.cursor()
        cursor.execute(sql, params)
        return cursor.fetchall()

    @staticmethod
    def _quote_identifier(identifier: str) -> str:
        safe = identifier.replace('"', '""')
        return f'"{safe}"'
