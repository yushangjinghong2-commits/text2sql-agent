from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

CURRENT_DIR = Path(__file__).resolve().parent
SRC_ROOT = CURRENT_DIR.parent.parent
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from text2sql_agent.agent import Text2SQLAgent
from text2sql_agent.spider import SpiderSchemaIndex, load_spider_samples


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run schema-only planning on Spider samples.")
    parser.add_argument("--tables", required=True, help="Path to Spider tables.json")
    parser.add_argument("--dataset", required=True, help="Path to Spider train/dev json")
    parser.add_argument("--limit", type=int, default=3, help="Number of samples to run")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    schema_index = SpiderSchemaIndex(args.tables)
    samples = load_spider_samples(args.dataset, limit=args.limit)
    agent = Text2SQLAgent(":memory:")

    outputs = []
    for sample in samples:
        schema = schema_index.get_schema(sample.db_id)
        payload = agent.run_with_schema(sample.question, schema)
        payload["db_id"] = sample.db_id
        payload["gold_query"] = sample.query
        outputs.append(payload)

    if args.pretty:
        print(json.dumps(outputs, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(outputs, ensure_ascii=False))


if __name__ == "__main__":
    main()
