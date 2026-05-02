from __future__ import annotations

import re

from .llm import (
    OpenAICompatibleClient,
    render_allowed_schema_objects,
    render_foreign_key_catalog,
    render_schema_summary,
)
from .models import QueryPlan, QuestionDecomposition, SchemaGraph
from .tools import AgentTools


class ReActPlanner:
    def __init__(self, tools: AgentTools) -> None:
        self.tools = tools

    def plan(self, decomposition: QuestionDecomposition, schema: SchemaGraph) -> QueryPlan:
        plan = QueryPlan(question=decomposition.raw_question)
        lowered_question = decomposition.raw_question.lower()

        selected_tables = decomposition.candidate_tables[:]
        if not selected_tables:
            selected_tables = self.tools.list_tables()[:1]
            AgentTools.record_react_step(
                plan,
                thought="No direct table mention was found.",
                action="fallback_list_tables",
                result={"selected_tables": selected_tables},
            )
        else:
            AgentTools.record_react_step(
                plan,
                thought="Matched candidate tables from the question.",
                action="use_direct_table_matches",
                result={"selected_tables": selected_tables},
            )

        if selected_tables:
            preview = self.tools.describe_table(selected_tables[0])
            AgentTools.record_react_step(
                plan,
                thought="Inspect the primary candidate table before drafting SQL.",
                action=f"describe_table({selected_tables[0]})",
                result=preview,
            )

        plan.selected_tables = selected_tables
        plan.selected_columns = decomposition.candidate_columns[:]
        plan.filters = decomposition.filters[:]
        plan.complexity_label = self._classify_complexity(
            selected_tables=selected_tables,
            requires_nested=decomposition.requires_nested,
        )
        if plan.complexity_label == "NESTED":
            plan.sub_questions = self._build_sub_questions(decomposition, selected_tables)
        AgentTools.record_react_step(
            plan,
            thought="Classify the question into an execution pattern inspired by DIN-SQL.",
            action="classify_complexity",
            result={
                "complexity_label": plan.complexity_label,
                "sub_questions": plan.sub_questions,
            },
        )

        if decomposition.grounded_filters:
            AgentTools.record_react_step(
                plan,
                thought="Use retrieval-pool value grounding to anchor filter columns before SQL generation.",
                action="apply_grounded_filters",
                result={"grounded_filters": decomposition.grounded_filters},
            )

        if len(selected_tables) >= 2:
            path = self.tools.find_join_path(selected_tables[0], selected_tables[1])
            if path:
                plan.join_path = path
                AgentTools.record_react_step(
                    plan,
                    thought="Multiple tables require a join path.",
                    action=f"find_join_path({selected_tables[0]}, {selected_tables[1]})",
                    result={"join_path": path},
                )

        literal_tokens = [token.strip("'") for token in decomposition.filters if token]
        for token in literal_tokens:
            if token.isdigit():
                continue
            if selected_tables:
                sample_column = self._pick_text_column(selected_tables[0], schema)
                if sample_column is not None:
                    sampled = self.tools.sample_values(selected_tables[0], sample_column, limit=5)
                    AgentTools.record_react_step(
                        plan,
                        thought="Check whether the current database stores values similar to the literal mention.",
                        action=f"sample_values({selected_tables[0]}, {sample_column})",
                        result={"table": selected_tables[0], "column": sample_column, "values": sampled},
                    )
            search_hits = self.tools.search_value(token, limit=5)
            if search_hits:
                AgentTools.record_react_step(
                    plan,
                    thought="Search the database for literal mentions that may ground filters.",
                    action=f"search_value({token})",
                    result={"keyword": token, "matches": search_hits},
                )
            else:
                AgentTools.record_react_step(
                    plan,
                    thought="Search the database for literal mentions that may ground filters.",
                    action=f"search_value({token})",
                    result={"keyword": token, "matches": []},
                    status="failed",
                    failure_reason="No matching literal values were found in the current database.",
                )

        if decomposition.requires_aggregation:
            plan.aggregation = "auto"
            AgentTools.record_react_step(
                plan,
                thought="The question suggests aggregation.",
                action="set_aggregation",
                result={"aggregation": "auto"},
            )

        if decomposition.requires_ordering:
            plan.order_by = "auto"
            plan.ordering_direction = self._infer_ordering_direction(lowered_question)
            plan.ordering_target = self._infer_ordering_target(decomposition)
            if "top " in lowered_question or "highest" in lowered_question or "lowest" in lowered_question:
                plan.limit_value = 1
            AgentTools.record_react_step(
                plan,
                thought="The question suggests ordering or ranking.",
                action="set_order_by",
                result={
                    "order_by": "auto",
                    "ordering_direction": plan.ordering_direction,
                    "ordering_target": plan.ordering_target,
                    "limit_value": plan.limit_value,
                },
            )

        if decomposition.requires_nested:
            plan.nested_strategy = "candidate_subquery"
            plan.set_operation = self._infer_set_operation(lowered_question)
            plan.subquery_goal = self._infer_subquery_goal(lowered_question)
            AgentTools.record_react_step(
                plan,
                thought="The question likely requires nested logic.",
                action="set_nested_strategy",
                result={
                    "nested_strategy": "candidate_subquery",
                    "set_operation": plan.set_operation,
                    "subquery_goal": plan.subquery_goal,
                },
            )

        if any(token in lowered_question for token in ["for each", "per ", "group by", "each "]):
            group_by = self._infer_group_by_columns(plan.selected_columns)
            if group_by:
                plan.group_by = group_by
                AgentTools.record_react_step(
                    plan,
                    thought="The question suggests grouped results.",
                    action="set_group_by",
                    result={"group_by": plan.group_by},
                )

        if any(token in lowered_question for token in ["having", "at least", "more than", "less than"]):
            if plan.aggregation is None:
                plan.aggregation = "auto"
            AgentTools.record_react_step(
                plan,
                thought="The question may require post-aggregation filtering.",
                action="mark_having_candidate",
                result={"having": plan.having, "aggregation": plan.aggregation},
            )

        return plan

    @staticmethod
    def _pick_text_column(table_name: str, schema: SchemaGraph) -> str | None:
        table = schema.tables[table_name]
        for column in table.columns:
            column_type = (column.data_type or "").lower()
            if column_type in {"text", "varchar", "char", "clob"}:
                return column.name
        for column in table.columns:
            if not re.search(r"\bid\b", column.name, flags=re.IGNORECASE):
                return column.name
        return None

    @staticmethod
    def _infer_ordering_direction(lowered_question: str) -> str:
        if any(token in lowered_question for token in ["descending", "desc", "highest", "largest", "most", "latest", "newest", "oldest to youngest"]):
            return "desc"
        if any(token in lowered_question for token in ["ascending", "asc", "lowest", "smallest", "least", "earliest", "youngest to oldest"]):
            return "asc"
        return "desc"

    @staticmethod
    def _infer_ordering_target(decomposition: QuestionDecomposition) -> str | None:
        if decomposition.candidate_columns:
            return decomposition.candidate_columns[-1]
        return None

    @staticmethod
    def _infer_group_by_columns(selected_columns: list[str]) -> list[str]:
        group_by = []
        for column in selected_columns:
            lowered = column.lower()
            if any(token in lowered for token in ["name", "title", "type", "category", "country", "state", "city", "class"]):
                group_by.append(column)
        return group_by[:2]

    @staticmethod
    def _infer_set_operation(lowered_question: str) -> str | None:
        if "except" in lowered_question or "but not" in lowered_question or "not in" in lowered_question:
            return "except"
        if "intersect" in lowered_question or "both" in lowered_question:
            return "intersect"
        if "union" in lowered_question or "either" in lowered_question:
            return "union"
        return None

    @staticmethod
    def _infer_subquery_goal(lowered_question: str) -> str | None:
        if any(token in lowered_question for token in ["average", "greater than average", "less than average"]):
            return "aggregate_comparison"
        if "exists" in lowered_question:
            return "exists_check"
        if "not in" in lowered_question:
            return "anti_membership"
        if any(token in lowered_question for token in ["highest", "lowest", "top", "maximum", "minimum"]):
            return "rank_extreme"
        return None

    @staticmethod
    def _classify_complexity(*, selected_tables: list[str], requires_nested: bool) -> str:
        if requires_nested:
            return "NESTED"
        if len(selected_tables) >= 2:
            return "NON-NESTED"
        return "EASY"

    @staticmethod
    def _build_sub_questions(
        decomposition: QuestionDecomposition,
        selected_tables: list[str],
    ) -> list[str]:
        question = decomposition.raw_question.strip().rstrip("?")
        lowered = question.lower()
        if "not in" in lowered or "except" in lowered or "but not" in lowered:
            return [f"Find the comparison set needed to exclude answers for: {question}"]
        if any(token in lowered for token in ["average", "greater than average", "less than average"]):
            return [f"Find the aggregate reference quantity needed to answer: {question}"]
        if any(token in lowered for token in ["highest", "lowest", "top", "maximum", "minimum"]):
            return [f"Find the ranking reference needed to answer: {question}"]
        if selected_tables:
            return [f"Find the intermediate result over {', '.join(selected_tables)} needed to answer: {question}"]
        return [f"Find the intermediate result needed to answer: {question}"]


class LLMReActPlanner(ReActPlanner):
    def __init__(self, tools: AgentTools, client: OpenAICompatibleClient, model: str) -> None:
        super().__init__(tools)
        self.client = client
        self.model = model

    def plan(self, decomposition: QuestionDecomposition, schema: SchemaGraph) -> QueryPlan:
        plan = super().plan(decomposition, schema)
        system = (
            "You refine Text-to-SQL plans for Spider-style SQLite tasks. "
            "Return only one JSON object with exactly these keys: "
            "complexity_label, sub_questions, selected_tables, selected_columns, aggregation, order_by, "
            "ordering_target, ordering_direction, limit_value, nested_strategy."
        )
        user = (
            f"Question:\n{decomposition.raw_question}\n\n"
            f"Current decomposition:\n{decomposition}\n\n"
            f"Current heuristic plan:\n{plan}\n\n"
            f"Schema summary:\n{render_schema_summary(schema, max_tables=8)}\n\n"
            f"Allowed schema objects:\n{render_allowed_schema_objects(schema)}\n\n"
            f"Foreign keys:\n{render_foreign_key_catalog(schema)}\n\n"
            "Example output:\n"
            "{\n"
            '  "complexity_label": "EASY",\n'
            '  "sub_questions": [],\n'
            '  "selected_tables": ["singer"],\n'
            '  "selected_columns": ["singer.Name", "singer.Country", "singer.Age"],\n'
            '  "aggregation": null,\n'
            '  "order_by": "auto_desc",\n'
            '  "ordering_target": "singer.Age",\n'
            '  "ordering_direction": "desc",\n'
            '  "limit_value": null,\n'
            '  "nested_strategy": null\n'
            "}\n\n"
            "Rules:\n"
            "- First classify the question as EASY, NON-NESTED, or NESTED\n"
            "- EASY: no join and no nested query is needed\n"
            "- NON-NESTED: join is needed but nested query is not needed\n"
            "- NESTED: nested query, set operation, IN/NOT IN, EXISTS, or aggregate comparison is needed\n"
            "- If complexity_label is NESTED, provide 1 short sub-question that captures the intermediate reasoning target\n"
            "- selected_tables must be exact table names from the schema\n"
            "- selected_columns must be exact fully qualified table.column names from the schema\n"
            "- Keep selected_tables small and relevant; do not include tables without semantic support\n"
            "- Prefer columns that match the question target, filter conditions, aggregation, or ordering\n"
            "- aggregation should be null, auto, count, sum, avg, min, or max\n"
            "- order_by should be null or a short marker such as auto_desc or auto_asc\n"
            "- ordering_target should be one fully qualified table.column when ordering is needed\n"
            "- ordering_direction should be null, asc, or desc\n"
            "- limit_value should be null or an integer when the question asks for top/bottom-k results\n"
            "- nested_strategy should be null, candidate_subquery, candidate_set_op, or candidate_exists\n"
            "- Keep the plan compact; do not include unnecessary intermediate detail\n"
            "- Respect value grounding and likely join structure; do not invent new schema objects"
        )
        try:
            payload, raw_response = self.client.chat_json_with_raw(
                model=self.model,
                system=system,
                user=user,
                max_tokens=2000,
            )
            plan.llm_raw_response = raw_response
            plan.complexity_label = self._safe_optional_str(payload.get("complexity_label"), plan.complexity_label)
            plan.sub_questions = self._safe_list_of_str(payload.get("sub_questions")) or plan.sub_questions
            selected_tables = self._safe_list_of_str(payload.get("selected_tables"))
            selected_columns = self._safe_list_of_str(payload.get("selected_columns"))
            if selected_tables:
                plan.selected_tables = selected_tables
            if selected_columns:
                plan.selected_columns = selected_columns
            plan.aggregation = self._safe_optional_str(payload.get("aggregation"), plan.aggregation)
            plan.order_by = self._safe_optional_str(payload.get("order_by"), plan.order_by)
            plan.ordering_target = self._safe_optional_str(payload.get("ordering_target"), plan.ordering_target)
            plan.ordering_direction = self._safe_optional_str(payload.get("ordering_direction"), plan.ordering_direction)
            plan.limit_value = self._safe_optional_int(payload.get("limit_value"), plan.limit_value)
            plan.nested_strategy = self._safe_optional_str(payload.get("nested_strategy"), plan.nested_strategy)
            if len(plan.selected_tables) >= 2:
                path = self.tools.find_join_path(plan.selected_tables[0], plan.selected_tables[1])
                if path:
                    plan.join_path = path
            AgentTools.record_react_step(
                plan,
                thought="Refine the query plan with the language model using schema and decomposition context.",
                action="llm_plan_refinement",
                result={
                    "complexity_label": plan.complexity_label,
                    "sub_questions": plan.sub_questions,
                    "selected_tables": plan.selected_tables,
                    "selected_columns": plan.selected_columns,
                    "aggregation": plan.aggregation,
                    "order_by": plan.order_by,
                    "ordering_target": plan.ordering_target,
                    "ordering_direction": plan.ordering_direction,
                    "limit_value": plan.limit_value,
                    "nested_strategy": plan.nested_strategy,
                },
            )
        except Exception as exc:
            AgentTools.record_react_step(
                plan,
                thought="Refine the query plan with the language model using schema and decomposition context.",
                action="llm_plan_refinement",
                result={"selected_tables": plan.selected_tables, "selected_columns": plan.selected_columns},
                status="failed",
                failure_reason=str(exc),
            )
        return plan

    @staticmethod
    def _safe_list_of_str(value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item) for item in value if str(item).strip()]

    @staticmethod
    def _safe_optional_str(value: object, default: str | None) -> str | None:
        if value is None:
            return default
        text = str(value).strip()
        if not text or text.lower() == "null":
            return None
        return text

    @staticmethod
    def _safe_optional_int(value: object, default: int | None) -> int | None:
        if value is None or value == "":
            return default
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return default
        return parsed if parsed > 0 else default
