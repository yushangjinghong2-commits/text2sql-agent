# Architecture

## Summary

This project turns DIN-SQL's prompt chain into a modular agent pipeline.

## Flow

```mermaid
flowchart TD
    A[Question] --> B[Decomposer]
    B --> C[Structured Decomposition]
    C --> D[Planner]
    D --> E[Agent Tools]
    E --> F[Schema Graph / DB Interface]
    D --> G[Query Plan + ReAct Trace]
    G --> H[SQL Generator]
    H --> I[SQL Candidate]
    I --> J[Verifier]
    J --> K[Database Execution]
    K --> L[Execution Feedback]
```

## Module Responsibilities

- `db_interface.py`
  Handles database connection, schema introspection, and SQL execution.

- `schema_graph.py`
  Converts schema metadata into a graph structure for table relations and join-path search.

- `decomposer.py`
  Converts natural language into a structured intermediate representation.

- `planner.py`
  Builds an executable query plan and records a ReAct-style trace.

- `tools.py`
  Defines agent-callable operations such as listing tables, describing tables, finding join paths, probing values, and validating SQL drafts.

- `sql_generator.py`
  Produces a SQL draft from the structured plan.

- `verifier.py`
  Executes SQL and turns success or failure into machine-usable feedback.

- `repairer.py`
  Applies a first-pass repair policy when SQL execution fails.

- `spider.py`
  Loads Spider schemas and samples without depending on a live SQLite file.

- `agent.py`
  Orchestrates the full end-to-end workflow.

## Why It Is Stronger Than DIN-SQL

- Modular instead of single-file
- Real database interface instead of prompt-only schema text
- Real schema graph instead of only textual foreign-key hints
- ReAct trace support instead of a fixed sequential script
- Ready for execution-based repair loops
