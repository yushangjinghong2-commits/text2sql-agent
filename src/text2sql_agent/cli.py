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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Text2SQL agent on a SQLite database.")
    parser.add_argument("--db", required=True, help="Path to a SQLite database file.")
    parser.add_argument("--question", required=True, help="Natural language question.")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    parser.add_argument("--use-llm", action="store_true", help="Use LLM-backed modules when API config is available.")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    agent = Text2SQLAgent(args.db, use_llm=args.use_llm)
    payload = agent.run(args.question)
    if args.pretty:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
