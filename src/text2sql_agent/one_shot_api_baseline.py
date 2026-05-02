from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

CURRENT_DIR = Path(__file__).resolve().parent
SRC_ROOT = CURRENT_DIR.parent.parent
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from text2sql_agent.db_interface import SQLiteInterface
from text2sql_agent.llm import (
    LLMConfig,
    OpenAICompatibleClient,
    render_foreign_key_catalog,
    render_schema_summary,
)
from text2sql_agent.schema_graph import SchemaGraphBuilder
from text2sql_agent.spider import load_spider_samples, resolve_spider_db_path
from text2sql_agent.sql_generator import SQLGenerator
from text2sql_agent.verifier import SQLVerifier


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run a direct one-shot API baseline on Spider without the multi-stage agent pipeline."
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
    parser.add_argument(
        "--max-schema-tables",
        type=int,
        default=None,
        help="Optional limit on number of tables rendered into the prompt.",
    )
    return parser


def build_one_shot_prompt(question: str, schema, *, max_schema_tables: int | None = None) -> tuple[str, str]:
    system = (
        "You are a Text-to-SQL model for Spider-style SQLite tasks. "
        "Return exactly one executable SQLite SQL query and nothing else. "
        "Do not return JSON. Do not return markdown. Do not explain your reasoning."
    )
    user = (
        f"Question:\n{question}\n\n"
        f"Schema summary:\n{render_schema_summary(schema, max_tables=max_schema_tables)}\n\n"
        f"Foreign keys:\n{render_foreign_key_catalog(schema)}\n\n"
        "Example output:\n"
        "SELECT COUNT(*) FROM singer\n\n"
        "Rules:\n"
        "- Output exactly one SQLite SELECT query\n"
        "- Use only tables and columns that exist in the schema\n"
        "- Follow the foreign keys when a join is required\n"
        "- Prefer Spider-style SQL without unnecessary aliases\n"
        "- If the question asks 'how many', prefer COUNT(*) unless a more specific count is clearly required"
    )
    return system, user


def extract_sql_from_response(content: str) -> str:
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3:
            text = "\n".join(lines[1:-1]).strip()

    if text.startswith("{") and text.endswith("}"):
        try:
            payload = json.loads(text)
            if isinstance(payload, dict) and "sql" in payload:
                text = str(payload["sql"]).strip()
        except json.JSONDecodeError:
            pass

    match = re.search(r"(?is)\bselect\b.+", text)
    if match:
        text = match.group(0).strip()

    text = text.split("\n\n")[0].strip()
    if text.endswith(";"):
        text = text[:-1].strip()
    return text


def run_batch(
    dataset_path: str,
    database_root: str,
    output_dir: str,
    *,
    spider_eval_path: str | None = None,
    tables_path: str | None = None,
    limit: int | None = None,
    etype: str = "all",
    max_schema_tables: int | None = None,
) -> dict[str, object]:
    config = LLMConfig.from_env(force=True)
    if config is None:
        raise RuntimeError(
            "Direct API baseline requires LLM configuration. "
            "Set OPENAI_API_KEY (or TEXT2SQL_API_KEY). "
            "Optional: set TEXT2SQL_OPENAI_BASE_URL and TEXT2SQL_LLM_MODEL."
        )

    client = OpenAICompatibleClient(config)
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
            f"[{sample_no}/{len(samples)}] db_id={sample.db_id} mode=one_shot_api elapsed={elapsed:.1f}s",
            flush=True,
        )

        db_path = resolve_spider_db_path(database_root, sample.db_id)
        db = SQLiteInterface(str(db_path))
        db.connect()
        try:
            schema = SchemaGraphBuilder().build(db)
            verifier = SQLVerifier(db)
            system, user = build_one_shot_prompt(
                sample.question,
                schema,
                max_schema_tables=max_schema_tables,
            )
            raw_response = client.chat(
                model=config.generator_model,
                system=system,
                user=user,
                max_tokens=2000,
            )
            predicted_sql = extract_sql_from_response(raw_response)
            if not predicted_sql:
                fallback_plan = SQLGenerator().generate(
                    plan=type("FallbackPlan", (), {
                        "selected_tables": [next(iter(schema.tables.keys()))],
                        "selected_columns": [],
                        "join_path": [],
                        "filters": [],
                        "grounded_filters_data": [],
                        "aggregation": None,
                        "group_by": [],
                        "having": [],
                        "order_by": None,
                        "ordering_target": None,
                        "ordering_direction": None,
                        "limit_value": None,
                        "nested_strategy": None,
                        "set_operation": None,
                        "subquery_goal": None,
                        "question": sample.question,
                    })(),
                    schema=schema,
                )
                predicted_sql = fallback_plan.sql

            prediction_lines.append(predicted_sql)
            gold_lines.append(f"{sample.query}\t{sample.db_id}")

            execution = verifier.verify(type("Candidate", (), {"sql": predicted_sql})())
            print(
                f"  -> execution_ok={execution.ok} rows_preview_count={len(execution.rows[:5])}",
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
                    "execution": {
                        "ok": execution.ok,
                        "sql": execution.sql,
                        "rows": execution.rows[:10],
                        "error": execution.error,
                        "summary": verifier.summarize(execution),
                    },
                    "prompt": {
                        "system": system,
                        "user": user,
                    },
                    "raw_response": raw_response,
                }
            )
        finally:
            db.close()

    predictions_path.write_text("\n".join(prediction_lines) + ("\n" if prediction_lines else ""), encoding="utf-8")
    gold_path.write_text("\n".join(gold_lines) + ("\n" if gold_lines else ""), encoding="utf-8")
    records_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")

    summary: dict[str, object] = {
        "dataset": dataset_path,
        "database_root": database_root,
        "output_dir": str(out_dir),
        "sample_count": len(samples),
        "elapsed_seconds": round(time.time() - started_at, 3),
        "predictions_file": str(predictions_path),
        "gold_file": str(gold_path),
        "records_file": str(records_path),
        "mode": "one_shot_api",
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
        max_schema_tables=args.max_schema_tables,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
