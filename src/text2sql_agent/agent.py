from __future__ import annotations

from dataclasses import asdict
from typing import Any

from .db_interface import SQLiteInterface
from .decomposer import LLMDecomposer, RuleBasedDecomposer
from .llm import LLMConfig, OpenAICompatibleClient
from .models import QueryPlan, QuestionDecomposition, RoutingDecision, SQLCandidate, SchemaGraph
from .planner import LLMReActPlanner, ReActPlanner
from .repairer import LLMRepairer, RuleBasedRepairer
from .retriever import SchemaValueRetriever
from .router import DirectSQLGenerator, LLMRouteDecider, RuleBasedRouteDecider
from .schema_graph import SchemaGraphBuilder
from .sql_generator import LLMSQLGenerator, SQLGenerator
from .tools import AgentTools
from .verifier import SQLVerifier


class Text2SQLAgent:
    def __init__(self, db_path: str, use_llm: bool | None = None) -> None:
        self.db = SQLiteInterface(db_path)
        self.graph_builder = SchemaGraphBuilder()
        requested_llm = bool(use_llm)
        self.llm_config = LLMConfig.from_env(force=requested_llm)
        self.use_llm = use_llm if use_llm is not None else self.llm_config is not None
        self.llm_client: OpenAICompatibleClient | None = None

        if self.use_llm and self.llm_config is None:
            raise RuntimeError(
                "LLM mode was requested, but LLM configuration is incomplete. "
                "Set OPENAI_API_KEY (or TEXT2SQL_API_KEY). "
                "Optional: set TEXT2SQL_OPENAI_BASE_URL and TEXT2SQL_LLM_MODEL."
            )

        if self.use_llm and self.llm_config is not None:
            self.llm_client = OpenAICompatibleClient(self.llm_config)
            self.route_decider = LLMRouteDecider(self.llm_client, self.llm_config.planner_model)
            self.direct_generator = DirectSQLGenerator(self.llm_client, self.llm_config.generator_model)
            self.decomposer = LLMDecomposer(
                self.llm_client,
                self.llm_config.decomposer_model,
                fallback=RuleBasedDecomposer(),
            )
            self.generator = LLMSQLGenerator(self.llm_client, self.llm_config.generator_model)
            self.repairer = LLMRepairer(self.llm_client, self.llm_config.repairer_model)
        else:
            self.route_decider = RuleBasedRouteDecider()
            self.direct_generator = None
            self.decomposer = RuleBasedDecomposer()
            self.generator = SQLGenerator()
            self.repairer = RuleBasedRepairer()

    def run(self, question: str) -> dict[str, object]:
        self.db.connect()
        try:
            schema = self.graph_builder.build(self.db)
            verifier = SQLVerifier(self.db)
            routing, retrieval_context = self._route(question, schema, use_db_tools=True)
            decomposition, plan, candidate = self._prepare(
                question,
                schema,
                use_db_tools=True,
                routing=routing,
                retrieval_context=retrieval_context,
            )
            result = verifier.verify(candidate)
            AgentTools.record_react_step(
                plan,
                thought="Execute the SQL draft against the database.",
                action="execute_sql",
                result={
                    "sql": result.sql,
                    "row_count": len(result.rows),
                    "rows_preview": result.rows[:5],
                }
                if result.ok
                else {"sql": result.sql},
                status="success" if result.ok else "failed",
                failure_reason=result.error if not result.ok else None,
            )
            if not result.ok and routing.route == "direct":
                AgentTools.record_react_step(
                    plan,
                    thought="The direct SQL route failed during execution, so fall back to the full planning pipeline.",
                    action="fallback_to_pipeline",
                    result={"failed_sql": candidate.sql},
                    status="failed",
                    failure_reason=result.error,
                )
                routing = RoutingDecision(
                    route="pipeline",
                    reason="Direct route failed during execution and was escalated to the full pipeline.",
                    confidence=routing.confidence,
                    relevant_tables=routing.relevant_tables,
                    llm_raw_response=routing.llm_raw_response,
                )
                decomposition, plan, candidate = self._prepare(
                    question,
                    schema,
                    use_db_tools=True,
                    routing=routing,
                    retrieval_context=retrieval_context,
                )
                result = verifier.verify(candidate)
                AgentTools.record_react_step(
                    plan,
                    thought="Execute the pipeline SQL draft against the database after direct-route fallback.",
                    action="execute_sql",
                    result={
                        "sql": result.sql,
                        "row_count": len(result.rows),
                        "rows_preview": result.rows[:5],
                    }
                    if result.ok
                    else {"sql": result.sql},
                    status="success" if result.ok else "failed",
                    failure_reason=result.error if not result.ok else None,
                )
            repair = None

            if not result.ok:
                repair = self.repairer.repair(candidate, result, plan, schema)
                if repair is not None:
                    AgentTools.record_react_step(
                        plan,
                        thought="Repair the failed SQL draft using execution feedback.",
                        action="repair_sql",
                        result={
                            "original_sql": repair.original_sql,
                            "repaired_sql": repair.repaired_sql,
                            "reason": repair.reason,
                        },
                        status="success",
                    )
                    candidate.sql = repair.repaired_sql
                    result = verifier.verify(candidate)
                    AgentTools.record_react_step(
                        plan,
                        thought="Execute the repaired SQL against the database.",
                        action="execute_sql",
                        result={
                            "sql": result.sql,
                            "row_count": len(result.rows),
                            "rows_preview": result.rows[:5],
                        }
                        if result.ok
                        else {"sql": result.sql},
                        status="success" if result.ok else "failed",
                        failure_reason=result.error if not result.ok else None,
                    )
                else:
                    AgentTools.record_react_step(
                        plan,
                        thought="Repair the failed SQL draft using execution feedback.",
                        action="repair_sql",
                        result={"original_sql": candidate.sql, "repaired_sql": None},
                        status="failed",
                        failure_reason="No applicable repair rule matched the current execution failure.",
                    )

            payload = self._base_payload(question, routing, decomposition, plan, candidate)
            payload.update(
                {
                    "sql_candidate": asdict(candidate),
                    "repair": asdict(repair) if repair is not None else None,
                    "execution": {
                        "ok": result.ok,
                        "sql": result.sql,
                        "rows": result.rows[:10],
                        "error": result.error,
                        "summary": verifier.summarize(result),
                    },
                }
            )
            return payload
        finally:
            self.db.close()

    def run_with_schema(self, question: str, schema: SchemaGraph) -> dict[str, object]:
        routing, retrieval_context = self._route(question, schema, use_db_tools=False)
        decomposition, plan, candidate = self._prepare(
            question,
            schema,
            use_db_tools=False,
            routing=routing,
            retrieval_context=retrieval_context,
        )
        return self._base_payload(question, routing, decomposition, plan, candidate)

    def _route(self, question: str, schema: SchemaGraph, use_db_tools: bool):
        retriever = SchemaValueRetriever(schema, db=self.db if use_db_tools else None)
        retrieval_context = retriever.retrieve(question)
        routing = self.route_decider.decide(question, schema, retrieval_context=retrieval_context)
        return routing, retrieval_context

    def _prepare(
        self,
        question: str,
        schema: SchemaGraph,
        use_db_tools: bool,
        *,
        routing: RoutingDecision,
        retrieval_context,
    ):
        tools = AgentTools(schema, db=self.db if use_db_tools else None)
        if routing.route == "direct" and self.direct_generator is not None:
            decomposition = QuestionDecomposition(
                raw_question=question,
                intent="text_to_sql",
                candidate_tables=routing.relevant_tables[:],
                candidate_columns=[],
                filters=[],
                grounded_filters=[],
                requires_aggregation=False,
                requires_ordering=False,
                requires_nested=False,
                notes=["Skipped full decomposition because the routing agent chose the direct SQL path."],
            )
            plan = QueryPlan(question=question)
            plan._use_llm_marker = bool(self.llm_client is not None and self.use_llm)
            plan.selected_tables = routing.relevant_tables[:]
            plan.react_trace.insert(
                0,
                {
                    "thought": "Route the question before choosing the SQL generation path.",
                    "action": "route_question",
                    "status": "success",
                    "result": asdict(routing),
                    "failure_reason": None,
                },
            )
            plan.react_trace.insert(
                1,
                {
                    "thought": "Retrieve schema and value evidence from the retrieval pool before direct SQL generation.",
                    "action": "retrieve_context",
                    "status": "success",
                    "result": {
                        "schema_hits": [
                            {
                                "item_id": hit.item_id,
                                "item_type": hit.item_type,
                                "table": hit.table,
                                "column": hit.column,
                                "score": hit.score,
                            }
                            for hit in retrieval_context.schema_hits
                        ],
                        "value_hits": [
                            {
                                "item_id": hit.item_id,
                                "table": hit.table,
                                "column": hit.column,
                                "score": hit.score,
                                "matched_value": hit.metadata.get("matched_value"),
                            }
                            for hit in retrieval_context.value_hits
                        ],
                    },
                    "failure_reason": None,
                },
            )
            candidate = self.direct_generator.generate(question, schema, routing.relevant_tables)
            validation = tools.validate_sql(candidate.sql)
            AgentTools.record_react_step(
                plan,
                thought="Validate the direct-route SQL draft against known schema before execution.",
                action="validate_sql",
                result=validation,
                status="success" if validation["ok"] else "failed",
                failure_reason="; ".join(validation["issues"]) if not validation["ok"] else None,
            )
            return decomposition, plan, candidate

        decomposition = self.decomposer.decompose(question, schema, retrieval_context=retrieval_context)
        planner = self._build_planner(tools)
        plan = planner.plan(decomposition, schema)
        plan._use_llm_marker = bool(self.llm_client is not None and self.use_llm)
        plan.grounded_filters_data = decomposition.grounded_filters
        plan.react_trace.insert(
            0,
            {
                "thought": "Route the question before choosing the SQL generation path.",
                "action": "route_question",
                "status": "success",
                "result": asdict(routing),
                "failure_reason": None,
            },
        )
        plan.react_trace.insert(
            1,
            {
                "thought": "Retrieve schema and value evidence from the retrieval pool before planning.",
                "action": "retrieve_context",
                "status": "success",
                "result": {
                    "schema_hits": [
                        {
                            "item_id": hit.item_id,
                            "item_type": hit.item_type,
                            "table": hit.table,
                            "column": hit.column,
                            "score": hit.score,
                        }
                        for hit in retrieval_context.schema_hits
                    ],
                    "value_hits": [
                        {
                            "item_id": hit.item_id,
                            "table": hit.table,
                            "column": hit.column,
                            "score": hit.score,
                            "matched_value": hit.metadata.get("matched_value"),
                        }
                        for hit in retrieval_context.value_hits
                    ],
                },
                "failure_reason": None,
            },
        )
        candidate = self.generator.generate(plan, schema)
        validation = tools.validate_sql(candidate.sql)
        AgentTools.record_react_step(
            plan,
            thought="Validate the SQL draft against known schema before execution.",
            action="validate_sql",
            result=validation,
            status="success" if validation["ok"] else "failed",
            failure_reason="; ".join(validation["issues"]) if not validation["ok"] else None,
        )
        return decomposition, plan, candidate

    def _build_planner(self, tools: AgentTools):
        if self.llm_client is not None and self.llm_config is not None and self.use_llm:
            return LLMReActPlanner(tools, self.llm_client, self.llm_config.planner_model)
        return ReActPlanner(tools)

    @staticmethod
    def _base_payload(question: str, routing, decomposition, plan, candidate) -> dict[str, Any]:
        return {
            "question": question,
            "runtime": {
                "use_llm": getattr(plan, "_use_llm_marker", None),
            },
            "routing": asdict(routing),
            "decomposition": asdict(decomposition),
            "plan": asdict(plan),
            "sql_candidate": asdict(candidate),
            "repair": None,
            "execution": None,
        }
