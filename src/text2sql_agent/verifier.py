from __future__ import annotations

from .db_interface import SQLiteInterface
from .models import ExecutionResult, SQLCandidate


class SQLVerifier:
    def __init__(self, db: SQLiteInterface) -> None:
        self.db = db

    def verify(self, candidate: SQLCandidate) -> ExecutionResult:
        return self.db.execute(candidate.sql)

    @staticmethod
    def summarize(result: ExecutionResult) -> str:
        if result.ok:
            return f"Execution succeeded with {len(result.rows)} row(s)."
        return f"Execution failed: {result.error}"

