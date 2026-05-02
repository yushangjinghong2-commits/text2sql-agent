# Text2SQL Agent

This project is a modular Text-to-SQL agent framework inspired by DIN-SQL, but redesigned as an engineering-oriented system instead of a single prompt script.

## Goals

- Provide a clean database interface
- Build a schema graph for table relations
- Decompose natural language questions into structured steps
- Support tool-based planning and ReAct-style execution
- Verify and repair generated SQL using execution feedback

## Architecture

```text
question
  -> decomposer
  -> planner
  -> tools/schema inspection
  -> sql generator
  -> verifier / execution
  -> repair loop
  -> final sql
```

## Layout

```text
text2sql-agent/
  src/text2sql_agent/
    agent.py
    cli.py
    db_interface.py
    decomposer.py
    models.py
    planner.py
    repairer.py
    schema_graph.py
    spider.py
    sql_generator.py
    tools.py
    verifier.py
```

## Current Status

V1 is a runnable skeleton:

- SQLite database connection
- schema extraction
- schema graph construction
- rule-based question decomposition
- tool-driven planning state
- schema inspection tools
- value probing tools
- lightweight SQL validation tools
- SQL draft generation
- execution + error feedback
- minimal repair loop
- Spider schema/sample adapter
- optional LLM-backed decomposer / planner / generator / repairer

LLM-backed decomposition, retrieval, and repair can be added later without changing the core control flow.

## Usage

```bash
python -m text2sql_agent.cli --db path/to/db.sqlite --question "List all students"
```

LLM mode:

```bash
set TEXT2SQL_USE_LLM=1
set OPENAI_API_KEY=your_key
set TEXT2SQL_LLM_MODEL=gpt-4o-mini
python -m text2sql_agent.cli --db path/to/db.sqlite --question "List all students" --use-llm
```

Spider schema-only mode:

```bash
python -m text2sql_agent.spider_runner --tables path/to/tables.json --dataset path/to/dev.json --limit 3 --pretty
```

Spider batch evaluation with optional LLM-backed modules:

```bash
python -m text2sql_agent.spider_eval_runner --dataset path/to/dev.json --database-root path/to/database --output-dir path/to/run --spider-eval path/to/evaluation.py --tables path/to/tables.json --etype all --use-llm
```

## Suggested Next Steps

1. Replace rule-based decomposer with an LLM-backed planner
2. Add schema retrieval on top of the schema graph
3. Add iterative repair using execution errors
4. Add Spider adapters for dataset-driven evaluation
