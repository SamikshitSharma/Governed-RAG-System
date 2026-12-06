"""Opt-in route wiring and synthetic question admission."""
from __future__ import annotations

import json
import os
import sqlite3
from functools import lru_cache
from pathlib import Path

from answer_generator import AnswerGenerator
from audit_logger import AuditLogger
from config import EMBEDDING_BACKEND
from experiments.corpus import SyntheticStore
from modern_rag.index import INDEX, SemanticIndex, snapshot
from modern_rag.pipeline import CONFIGURATION, PROMPT_VERSION, run
from modern_rag.providers import EMBED, GENERATE, VERIFY, Provider, RUNTIME, Unavailable, key_file, live_ledger
from query import run_query

FALLBACK_STORE = RUNTIME / "legacy-synthetic-v1"
QUESTIONS = Path(__file__).with_name("engineering_cases.json")


def active() -> bool:
    return os.environ.get("OP07_MODE") == "semantic"


@lru_cache(maxsize=1)
def index() -> SemanticIndex:
    version, chunks = snapshot()
    return SemanticIndex(INDEX, version, chunks)


def provider_enabled() -> bool:
    if os.getenv("OP07_APPROVED") != "1":
        return False
    try:
        for provider in ("openai", "anthropic"):
            key_file(provider)
            if not 1 <= int(os.environ[f"OP07_{provider.upper()}_CENTS"]) <= 50:
                return False
    except (Unavailable, OSError, ValueError, KeyError):
        return False
    return True


def allowed_question(question: str, role: str) -> bool:
    # Exact admission intentionally keeps arbitrary free text outside hosted providers.
    receipt = json.loads(QUESTIONS.read_bytes())
    return any(case["question"] == question and case["role"] == role for case in receipt["cases"])


def fallback(question, subject, role, reason, usage, hosted=None):
    class DecoratedAudit(AuditLogger):
        def log_rag_response(self, response):
            response.pipeline_stages["release"].update(
                verification_backend="local-exact" if response.generated_answer else None,
                embedding_model="signed-token-hash-v1", embedding_dimensions=256,
                configuration_version=CONFIGURATION, prompt_version=PROMPT_VERSION,
                fallback_reason=reason, provider_usage=list(usage),
            )
            if hosted:
                governance = response.pipeline_stages["release"]
                total = round(hosted["hosted_elapsed_ms"] + response.total_latency_ms, 2)
                governance["timings_ms"].update(fallback_ms=response.total_latency_ms, total=total)
                governance.update(hosted)
                response.total_latency_ms = total
            super().log_rag_response(response)

    if not (FALLBACK_STORE / "synthetic-inventory.json").is_file():
        raise Unavailable("Isolated local fallback index must be prepared.")
    if EMBEDDING_BACKEND != "local":
        raise Unavailable("Local fallback requires signed-token hashing.")
    store = SyntheticStore(FALLBACK_STORE)
    return run_query(question, subject, role, store=store, audit=DecoratedAudit(),
                     generator=AnswerGenerator(governed=True))


def execute(question, subject, role, *, scope="interactive", observe=None):
    def local(reason, usage, hosted=None):
        return fallback(question, subject, role, reason, usage, hosted)

    if not allowed_question(question, role):
        return local("question-outside-approved-synthetic-fixture", [])
    if not provider_enabled() or not index().ready():
        return local("hosted-configuration-or-index-unavailable", [])
    try:
        ledger = live_ledger()
    except (Unavailable, OSError, sqlite3.Error):
        return local("hosted-allocation-unavailable", [])
    provider = Provider(ledger, scope)
    provider.begin_query()
    return run(question, subject, role, index(), provider, local, observe=observe)


def system():
    index_ready = index().ready()
    configured = provider_enabled()
    ready = index_ready and configured
    return dict(
        profile="operation07-semantic",
        configured_vector_store="sqlite-hybrid",
        vector_store="sqlite-hybrid" if ready else "chromadb",
        learned_index=EMBED if index_ready else None,
        local_fallback="signed-token-hash-v1",
        corpus=index().manifest["corpus_version"],
        configured_inference=GENERATE if ready else "local-extractive",
        verification_backend=VERIFY if ready else "local-exact",
        embedding_model=EMBED if ready else "signed-token-hash-v1",
        provider_status="configured" if configured else "disabled",
        admin=False,
    )


def inventory(role):
    if not (index().ready() and provider_enabled()):
        return SyntheticStore(FALLBACK_STORE).authorized_inventory(role)
    names = sorted(c.metadata.source_file for c in index().chunks.values() if index().allowed(c, role))
    return names, len(names)
