from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path

CURRENT_DIR = Path(__file__).resolve().parent
SRC_ROOT = CURRENT_DIR.parent.parent
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from text2sql_agent.agent import Text2SQLAgent
from text2sql_agent.models import RoutingDecision
from text2sql_agent.spider import load_spider_samples, resolve_spider_db_path
from text2sql_agent.verifier import SQLVerifier


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run batch Spider evaluation with the direct-only LLM SQL path."
    )
    parser.add_argument("--dataset", required=True, help="Path to Spider dataset json, e.g. dev.json")
    parser.add_argument("--database-root", required=True, help="Path to Spider database directory")
    parser.add_argument("--output-dir", required=True, help="Directory for predictions, gold file, and logs")
    parser.add_argument("--spider-eval", help="Optional path to Spider official evaluation.py")
    parser.add_argument("--tables", help="Optional path to Spider tables.json, required if --spider-eval is used")
    parser.add_argument("--limit", type=int, help="Optional number of samples to run")
    parser.add_argument(
        "--etype",
        default="all",
        choices=["all", "exec", "match"],
        help="Evaluation type for Spider official script",
    )
    parser.add_argument("--use-llm", action="store_true", help="Use LLM-backed direct SQL generation.")
    return parser


def _rank_tables_from_retrieval(retrieval_context) -> list[str]:
    ordered: list[str] = []
    for hit in retrieval_context.schema_hits + retrieval_context.value_hits:
        if hit.table and hit.table not in ordered:
            ordered.append(hit.table)
    return ordered


def run_batch(
    dataset_path: str,
    database_root: str,
    output_dir: str,
    *,
    spider_eval_path: str | None = None,
    tables_path: str | None = None,
    limit: int | None = None,
    etype: str = "all",
    use_llm: bool = False,
) -> dict[str, object]:
    if not use_llm:
        raise ValueError("The direct-only runner requires --use-llm because the direct generator is LLM-backed.")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    samples = load_spider_samples(dataset_path, limit=limit)
    predictions_path = out_dir / "predictions.txt"
    gold_path = out_dir / "gold.txt"
    records_path = out_dir / "records.json"

    records: list[dict[str, object]] = []
    prediction_lines: list[str] = []
    gold_lines: list[str] = []
    started_at = time.time()

    for index, sample in enumerate(samples):
        sample_no = index + 1
        elapsed = time.time() - started_at
        print(
            f"[{sample_no}/{len(samples)}] db_id={sample.db_id} mode=direct-only use_llm={use_llm} elapsed={elapsed:.1f}s",
            flush=True,
        )

        db_path = resolve_spider_db_path(database_root, sample.db_id)
        agent = Text2SQLAgent(str(db_path), use_llm=use_llm)
        agent.db.connect()
        try:
            schema = agent.graph_builder.build(agent.db)
            verifier = SQLVerifier(agent.db)

            original_routing, retrieval_context = agent._route(sample.question, schema, use_db_tools=True)
            relevant_tables = original_routing.relevant_tables or _rank_tables_from_retrieval(retrieval_context)[:5]
            forced_routing = RoutingDecision(
                route="direct",
                reason="Forced direct-only evaluation baseline.",
                confidence=1.0,
                relevant_tables=relevant_tables,
                llm_raw_response=original_routing.llm_raw_response,
            )

            decomposition, plan, candidate = agent._prepare(
                sample.question,
                schema,
                use_db_tools=True,
                routing=forced_routing,
                retrieval_context=retrieval_context,
            )
            result = verifier.verify(candidate)
            predicted_sql = candidate.sql
            prediction_lines.append(predicted_sql)
            gold_lines.append(f"{sample.query}\t{sample.db_id}")

            row_count = len(result.rows) if isinstance(result.rows, list) else 0
            print(
                f"  -> execution_ok={result.ok} rows_preview_count={row_count}",
                flush=True,
            )

            records.append(
                {
                    "index": index,
                    "db_id": sample.db_id,
                    "db_path": str(db_path),
                    "question": sample.question,
                    "gold_query": sample.query,
                    "predicted_sql": predicted_sql,
                    "original_routing": asdict(original_routing),
                    "routing": asdict(forced_routing),
                    "retrieval_context": {
                        "question": retrieval_context.question,
                        "schema_hits": [asdict(hit) for hit in retrieval_context.schema_hits],
                        "value_hits": [asdict(hit) for hit in retrieval_context.value_hits],
                    },
                    "sql_candidate": asdict(candidate),
                    "execution": {
                        "ok": result.ok,
                        "sql": result.sql,
                        "rows": result.rows[:10],
                        "error": result.error,
                        "summary": verifier.summarize(result),
                    },
                    "plan": asdict(plan),
                    "decomposition": asdict(decomposition),
                    "repair": None,
                }
            )
        finally:
            agent.db.close()

    predictions_path.write_text("\n".join(prediction_lines) + ("\n" if prediction_lines else ""), encoding="utf-8")
    gold_path.write_text("\n".join(gold_lines) + ("\n" if gold_lines else ""), encoding="utf-8")
    records_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")

    summary: dict[str, object] = {
        "dataset": dataset_path,
        "database_root": database_root,
        "output_dir": str(out_dir),
        "sample_count": len(samples),
        "mode": "direct-only",
        "elapsed_seconds": round(time.time() - started_at, 3),
        "predictions_file": str(predictions_path),
        "gold_file": str(gold_path),
        "records_file": str(records_path),
        "evaluation": None,
    }

    if spider_eval_path:
        if not tables_path:
            raise ValueError("--tables is required when --spider-eval is used")
        eval_cmd = [
            sys.executable,
            spider_eval_path,
            "--gold",
            str(gold_path),
            "--pred",
            str(predictions_path),
            "--db",
            database_root,
            "--table",
            tables_path,
            "--etype",
            etype,
        ]
        completed = subprocess.run(eval_cmd, capture_output=True, text=True, check=False)
        evaluation_stdout = completed.stdout
        evaluation_stderr = completed.stderr
        (out_dir / "evaluation_stdout.txt").write_text(evaluation_stdout, encoding="utf-8")
        if evaluation_stderr:
            (out_dir / "evaluation_stderr.txt").write_text(evaluation_stderr, encoding="utf-8")
        summary["evaluation"] = {
            "command": eval_cmd,
            "returncode": completed.returncode,
            "stdout_file": str(out_dir / "evaluation_stdout.txt"),
            "stderr_file": str(out_dir / "evaluation_stderr.txt") if evaluation_stderr else None,
        }

    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    args = build_parser().parse_args()
    summary = run_batch(
        dataset_path=args.dataset,
        database_root=args.database_root,
        output_dir=args.output_dir,
        spider_eval_path=args.spider_eval,
        tables_path=args.tables,
        limit=args.limit,
        etype=args.etype,
        use_llm=args.use_llm,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
