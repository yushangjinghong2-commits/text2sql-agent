from __future__ import annotations

from collections import deque

from .db_interface import SQLiteInterface
from .models import SchemaGraph


class SchemaGraphBuilder:
    def build(self, db: SQLiteInterface) -> SchemaGraph:
        graph = SchemaGraph()
        for table_name in db.list_tables():
            table_info = db.get_table_info(table_name)
            graph.tables[table_name] = table_info
            graph.adjacency.setdefault(table_name, set())
            for fk in table_info.foreign_keys:
                graph.foreign_keys.append(fk)
                graph.adjacency.setdefault(fk.source_table, set()).add(fk.target_table)
                graph.adjacency.setdefault(fk.target_table, set()).add(fk.source_table)
        return graph

    @staticmethod
    def find_join_path(graph: SchemaGraph, start: str, target: str) -> list[str]:
        if start == target:
            return [start]
        queue: deque[tuple[str, list[str]]] = deque([(start, [start])])
        visited = {start}
        while queue:
            node, path = queue.popleft()
            for neighbor in graph.adjacency.get(node, set()):
                if neighbor in visited:
                    continue
                next_path = path + [neighbor]
                if neighbor == target:
                    return next_path
                visited.add(neighbor)
                queue.append((neighbor, next_path))
        return []

