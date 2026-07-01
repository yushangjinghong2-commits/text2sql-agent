from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ColumnInfo:
    table: str
    name: str
    data_type: str
    not_null: bool = False
    primary_key: bool = False


@dataclass
class ForeignKeyInfo:
    source_table: str
    source_column: str
    target_table: str
    target_column: str


@dataclass
class TableInfo:
    name: str
    columns: list[ColumnInfo] = field(default_factory=list)
    primary_keys: list[str] = field(default_factory=list)
    foreign_keys: list[ForeignKeyInfo] = field(default_factory=list)


@dataclass
class SchemaGraph:
    tables: dict[str, TableInfo] = field(default_factory=dict)
    foreign_keys: list[ForeignKeyInfo] = field(default_factory=list)
    adjacency: dict[str, set[str]] = field(default_factory=dict)


@dataclass
class QuestionDecomposition:
    raw_question: str
    intent: str
    llm_raw_response: str | None = None
    candidate_tables: list[str] = field(default_factory=list)
    candidate_columns: list[str] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)
    grounded_filters: list[dict[str, str]] = field(default_factory=list)
    requires_aggregation: bool = False
    requires_ordering: bool = False
    requires_nested: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass
class RetrievalHit:
    item_id: str
    item_type: str
    table: str | None
    column: str | None
    text: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class RetrievalContext:
    question: str
    schema_hits: list[RetrievalHit] = field(default_factory=list)
    value_hits: list[RetrievalHit] = field(default_factory=list)


@dataclass
class RoutingDecision:
    route: str
    reason: str
    confidence: float = 0.0
    relevant_tables: list[str] = field(default_factory=list)
    llm_raw_response: str | None = None


@dataclass
class QueryPlan:
    question: str
    llm_raw_response: str | None = None
    complexity_label: str | None = None
    sub_questions: list[str] = field(default_factory=list)
    selected_tables: list[str] = field(default_factory=list)
    selected_columns: list[str] = field(default_factory=list)
    join_path: list[str] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)
    grounded_filters_data: list[dict[str, str]] = field(default_factory=list)
    aggregation: str | None = None
    group_by: list[str] = field(default_factory=list)
    having: list[str] = field(default_factory=list)
    order_by: str | None = None
    ordering_target: str | None = None
    ordering_direction: str | None = None
    limit_value: int | None = None
    nested_strategy: str | None = None
    set_operation: str | None = None
    subquery_goal: str | None = None
    react_trace: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class SQLCandidate:
    sql: str
    rationale: str = ""
    llm_raw_response: str | None = None


@dataclass
class ExecutionResult:
    ok: bool
    sql: str
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class RepairAttempt:
    original_sql: str
    repaired_sql: str
    reason: str
    llm_raw_response: str | None = None
