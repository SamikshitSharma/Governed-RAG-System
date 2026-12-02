"""Explicit, bounded provider transport. No prompt or credential is persisted."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx
from pydantic import BaseModel, ConfigDict

from config import BASE_DIR

EMBED = "text-embedding-3-small"
GENERATE = "gpt-5.4-mini-2026-03-17"
VERIFY = "claude-haiku-5-5"
RUNTIME = BASE_DIR.parent / ".operation-07-runtime"
MAX_INPUT = 12_288
MAX_OUTPUT = 768
DIMENSIONS = 1536


class Unavailable(RuntimeError):
    """Safe provider or budget failure with no response body."""


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


@dataclass(frozen=True)
class Model:
    provider: str
    name: str
    input_rate: int
    output_rate: int


# Rates in USD nanodollars per token, standard short-context API tier.
MODELS = {
    EMBED: Model("openai", EMBED, 20, 0),
    GENERATE: Model("openai", GENERATE, 750, 4500),
    VERIFY: Model("anthropic", VERIFY, 100, 500),
}


class Ledger:
    def __init__(self, file: Path, limits: dict[str, tuple[int, int]]):
        self.file = file
        self.limits = limits
        with closing(sqlite3.connect(file, timeout=5)) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS calls (
                id INTEGER PRIMARY KEY, provider TEXT NOT NULL, model TEXT NOT NULL,
                phase TEXT NOT NULL, scope TEXT NOT NULL, estimated INTEGER NOT NULL,
                charged INTEGER NOT NULL, input_tokens INTEGER, output_tokens INTEGER,
                result TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")

    def reserve(self, model: Model, phase: str, scope: str, input_limit: int, output_limit: int) -> int:
        if input_limit < 1 or output_limit < 0 or scope not in {"interactive", "development", "experiment"}:
            raise Unavailable("Invalid request budget.")
        max_count, max_nanos = self.limits.get(model.provider, (0, 0))
        estimated = input_limit * model.input_rate + output_limit * model.output_rate
        with closing(sqlite3.connect(self.file, timeout=5)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            count, total = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(charged), 0) FROM calls WHERE provider=?", (model.provider,)
            ).fetchone()
            if count >= max_count or total + estimated > max_nanos:
                raise Unavailable("Provider allocation exhausted.")
            return conn.execute(
                "INSERT INTO calls(provider, model, phase, scope, estimated, charged, result)"
                " VALUES (?,?,?,?,?,?,?)",
                (model.provider, model.name, phase, scope, estimated, estimated, "reserved"),
            ).lastrowid

    def complete(self, call_id: int, model: Model, incoming, outgoing, result: str) -> dict:
        known = all(type(value) is int and value >= 0 for value in (incoming, outgoing))
        cost = incoming * model.input_rate + outgoing * model.output_rate if known else None
        with closing(sqlite3.connect(self.file, timeout=5)) as conn, conn:
            charged = conn.execute(
                "UPDATE calls SET charged=COALESCE(?,charged), input_tokens=?, output_tokens=?,"
                " result=? WHERE id=? AND result='reserved' RETURNING charged",
                (cost, incoming if known else None, outgoing if known else None, result, call_id),
            ).fetchone()
        if charged is None:
            raise Unavailable("Provider accounting unavailable.")
        return dict(provider=model.provider, model=model.name, input_tokens=incoming if known else None,
                    output_tokens=outgoing if known else None, cost_nanodollars=charged[0],
                    cost_basis="reported-tokens" if known else "reservation", ledger_id=call_id, status=result)


def key_file(provider: str) -> Path:
    configured = os.environ.get(f"OP07_{provider.upper()}_KEY_FILE")
    if not configured:
        raise Unavailable("Provider key file is not configured.")
    path = Path(configured).resolve()
    if (path.drive.casefold() != BASE_DIR.drive.casefold() or BASE_DIR in path.parents
            or BASE_DIR.parent / "Governed-RAG-System" in path.parents
            or BASE_DIR.parent / "Governed_RAG_Backup" in path.parents):
        raise Unavailable("Key file must be on the workspace drive outside accepted and development checkouts.")
    try:
        if not path.is_file() or not 0 < path.stat().st_size <= 512:
            raise Unavailable("Invalid provider key file.")
    except OSError:
        raise Unavailable("Provider key file unavailable.") from None
    return path


def _private_key(provider: str) -> str:
    path = key_file(provider)
    try:
        key = path.read_text(encoding="utf-8-sig").strip()
    except OSError:
        raise Unavailable("Provider key file unavailable.") from None
    if not key or any(c.isspace() for c in key):
        raise Unavailable("Invalid provider key file.")
    return key


def live_ledger() -> Ledger:
    if os.environ.get("OP07_APPROVED") != "1":
        raise Unavailable("Live provider use is disabled.")
    RUNTIME.mkdir(exist_ok=True)
    limits = {}
    for provider in ("openai", "anthropic"):
        try:
            cents = int(os.getenv(f"OP07_{provider.upper()}_CENTS", "0"))
        except ValueError:
            raise Unavailable("Invalid allocation.") from None
        if not 0 <= cents <= 50:
            raise Unavailable("Invalid allocation.")
        limits[provider] = (64, cents * 10_000_000)
    return Ledger(RUNTIME / "provider-ledger.sqlite", limits)


class Provider:
    def __init__(self, ledger: Ledger, scope: str, key_reader: Callable[[str], str] = _private_key):
        self.ledger = ledger
        self.scope = scope
        self.key_reader = key_reader
        self.usage: list[dict] = []

    def _call(self, model: Model, phase: str, payload_size: int, max_output: int, invoke):
        # UTF-8 bytes plus protocol headroom intentionally overestimate token count.
        bound = payload_size + 768
        if bound > MAX_INPUT:
            raise Unavailable("Provider payload exceeds stage budget.")
        key = self.key_reader(model.provider)
        call_id = self.ledger.reserve(model, phase, self.scope, bound, max_output)
        try:
            result, incoming, outgoing, complete = invoke(key)
        except Exception:
            self.usage.append(self.ledger.complete(call_id, model, None, None, "transport-failure"))
            raise Unavailable("Provider call unavailable.") from None
        status = "complete" if complete else "incomplete"
        self.usage.append(self.ledger.complete(call_id, model, incoming, outgoing, status))
        if not complete:
            raise Unavailable("Provider returned an incomplete or mismatched response.")
        return result

    def embed(self, texts: list[str], phase: str) -> list[list[float]]:
        if (phase not in {"index_embedding", "query_embedding"} or not 1 <= len(texts) <= 8
                or any(not text.strip() or len(text.encode()) > 2048 for text in texts)):
            raise Unavailable("Embedding batch outside configured limits.")

        def invoke(key):
            from openai import OpenAI

            with OpenAI(api_key=key, base_url="https://api.openai.com/v1", max_retries=0, timeout=12,
                        http_client=httpx.Client(trust_env=False, timeout=12)) as client:
                result = client.embeddings.create(model=EMBED, input=texts, dimensions=DIMENSIONS,
                                                  encoding_format="float")
            rows = sorted(result.data, key=lambda entry: entry.index)
            valid = result.model == EMBED and [row.index for row in rows] == list(range(len(texts)))
            return [row.embedding for row in rows], result.usage.prompt_tokens, 0, valid

        return self._call(MODELS[EMBED], phase, sum(len(text.encode()) for text in texts), 0, invoke)

    def structured(self, model_id: str, phase: str, instruction: str, payload: dict, schema: type[Contract]):
        model = MODELS[model_id]
        prompt = json.dumps(payload, ensure_ascii=False)
        shape = schema.model_json_schema()
        size = len((instruction + prompt + json.dumps(shape)).encode())

        def invoke(key):
            if model.provider == "openai":
                from openai import OpenAI

                with OpenAI(api_key=key, base_url="https://api.openai.com/v1", max_retries=0, timeout=12,
                            http_client=httpx.Client(trust_env=False, timeout=12)) as client:
                    result = client.responses.create(
                        model=model_id, instructions=instruction, input=prompt, tools=[], store=False,
                        reasoning={"effort": "none"}, max_output_tokens=MAX_OUTPUT,
                        text={"format": {"type": "json_schema", "name": "stage_result",
                                         "strict": True, "schema": shape}},
                    )
                usage = result.usage
                return (result.output_text, getattr(usage, "input_tokens", None),
                        getattr(usage, "output_tokens", None),
                        result.model == model_id and result.status == "completed")
            from anthropic import Anthropic, DefaultHttpxClient

            with Anthropic(api_key=key, base_url="https://api.anthropic.com", max_retries=0, timeout=12,
                           http_client=DefaultHttpxClient(trust_env=False, timeout=12)) as client:
                result = client.messages.create(
                    model=model_id, system=instruction, messages=[{"role": "user", "content": prompt}],
                    max_tokens=MAX_OUTPUT, thinking={"type": "disabled"},
                    output_config={"effort": "low", "format": {"type": "json_schema", "schema": shape}},
                )
            text = "".join(block.text for block in result.content if block.type == "text")
            return (text, result.usage.input_tokens, result.usage.output_tokens,
                    result.model == model_id and result.stop_reason == "end_turn")

        raw = self._call(model, phase, size, MAX_OUTPUT, invoke)
        try:
            return schema.model_validate_json(raw)
        except (ValueError, TypeError):
            raise Unavailable("Provider stage schema validation failed.") from None
