from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

from .models import RetrievalContext, SchemaGraph


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class LLMConfig:
    api_key: str
    base_url: str
    default_model: str
    decomposer_model: str
    planner_model: str
    generator_model: str
    repairer_model: str
    temperature: float = 0.0
    timeout_seconds: int = 60
    deepseek_thinking: str = "disabled"

    @classmethod
    def from_env(cls, *, force: bool = False) -> LLMConfig | None:
        if not force and not _env_flag("TEXT2SQL_USE_LLM", default=False):
            return None
        api_key = (os.getenv("OPENAI_API_KEY") or os.getenv("TEXT2SQL_API_KEY") or "").strip()
        if not api_key:
            return None
        try:
            api_key.encode("ascii")
        except UnicodeEncodeError as exc:
            raise RuntimeError(
                "OPENAI_API_KEY/TEXT2SQL_API_KEY contains non-ASCII characters. "
                "Set it to the real API key, not a placeholder such as '你的API_KEY'."
            ) from exc
        base_url = os.getenv("TEXT2SQL_OPENAI_BASE_URL", "https://api.openai.com/v1").strip()
        default_model = os.getenv("TEXT2SQL_LLM_MODEL", "gpt-4o-mini").strip()
        deepseek_thinking = os.getenv("TEXT2SQL_DEEPSEEK_THINKING", "disabled").strip().lower()
        if deepseek_thinking not in {"enabled", "disabled"}:
            raise RuntimeError("TEXT2SQL_DEEPSEEK_THINKING must be either 'enabled' or 'disabled'.")
        return cls(
            api_key=api_key,
            base_url=base_url.rstrip("/"),
            default_model=default_model,
            decomposer_model=os.getenv("TEXT2SQL_DECOMPOSER_MODEL", default_model),
            planner_model=os.getenv("TEXT2SQL_PLANNER_MODEL", default_model),
            generator_model=os.getenv("TEXT2SQL_GENERATOR_MODEL", default_model),
            repairer_model=os.getenv("TEXT2SQL_REPAIRER_MODEL", default_model),
            temperature=float(os.getenv("TEXT2SQL_LLM_TEMPERATURE", "0")),
            timeout_seconds=int(os.getenv("TEXT2SQL_LLM_TIMEOUT", "60")),
            deepseek_thinking=deepseek_thinking,
        )


class OpenAICompatibleClient:
    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def chat(self, *, model: str, system: str, user: str, max_tokens: int = 1200) -> str:
        url = f"{self.config.base_url}/chat/completions"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.config.temperature,
            "max_tokens": max_tokens,
        }
        if "deepseek" in self.config.base_url.lower():
            payload["thinking"] = {"type": self.config.deepseek_thinking}
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"LLM HTTP error {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"LLM connection error: {exc}") from exc

        parsed = json.loads(raw)
        try:
            return parsed["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected LLM response payload: {parsed}") from exc

    def chat_json(self, *, model: str, system: str, user: str, max_tokens: int = 1200) -> dict:
        content = self.chat(model=model, system=system, user=user, max_tokens=max_tokens)
        return self._extract_json(content)

    def chat_json_with_raw(self, *, model: str, system: str, user: str, max_tokens: int = 1200) -> tuple[dict, str]:
        content = self.chat(model=model, system=system, user=user, max_tokens=max_tokens)
        return self._extract_json(content), content

    @staticmethod
    def _extract_json(content: str) -> dict:
        stripped = content.strip()
        if stripped.startswith("```"):
            lines = stripped.splitlines()
            if len(lines) >= 3:
                stripped = "\n".join(lines[1:-1]).strip()
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start == -1 or end == -1 or end < start:
            raise RuntimeError(f"Expected JSON object in LLM response, got: {content}")
        return json.loads(stripped[start : end + 1])


def render_schema_summary(schema: SchemaGraph, max_tables: int | None = None) -> str:
    lines = []
    table_names = list(schema.tables.keys())
    if max_tables is not None:
        table_names = table_names[:max_tables]
    for table_name in table_names:
        table = schema.tables[table_name]
        columns = ", ".join(column.name for column in table.columns)
        fks = ", ".join(
            f"{fk.source_table}.{fk.source_column}={fk.target_table}.{fk.target_column}"
            for fk in table.foreign_keys
        )
        lines.append(f"Table {table_name}: columns=[{columns}]")
        if fks:
            lines.append(f"Foreign keys for {table_name}: [{fks}]")
    return "\n".join(lines)


def render_retrieval_summary(context: RetrievalContext | None) -> str:
    if context is None:
        return "No retrieval context available."
    schema_lines = [
        f"{hit.item_type}::{hit.item_id} score={hit.score:.2f}"
        + (f" table={hit.table}" if hit.table else "")
        + (f" column={hit.column}" if hit.column else "")
        for hit in context.schema_hits[:8]
    ]
    value_lines = [
        f"value::{hit.item_id} score={hit.score:.2f} matched={hit.metadata.get('matched_value')}"
        for hit in context.value_hits[:8]
    ]
    return "Schema hits:\n" + "\n".join(schema_lines or ["<none>"]) + "\nValue hits:\n" + "\n".join(value_lines or ["<none>"])


def render_allowed_schema_objects(schema: SchemaGraph) -> str:
    lines = []
    for table_name, table in schema.tables.items():
        qualified = ", ".join(f"{table_name}.{column.name}" for column in table.columns)
        lines.append(f"{table_name}: {qualified}")
    return "\n".join(lines)


def render_foreign_key_catalog(schema: SchemaGraph) -> str:
    if not schema.foreign_keys:
        return "<none>"
    return "\n".join(
        f"{fk.source_table}.{fk.source_column} = {fk.target_table}.{fk.target_column}"
        for fk in schema.foreign_keys
    )


def render_grounding_hints(context: RetrievalContext | None) -> str:
    if context is None:
        return "<none>"
    grounded = []
    for hit in context.value_hits[:10]:
        if hit.table and hit.column:
            grounded.append(
                f"{hit.metadata.get('matched_value')} -> {hit.table}.{hit.column}"
            )
    return "\n".join(grounded or ["<none>"])
