"""Finite hosted development pilot on the workstation's authoritative ledger."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sqlite3

from config import RELEASE_MODE
from enterprise.catalog import Catalog, Rejected
from modern_rag.providers import Ledger, Provider, RUNTIME as OP07_RUNTIME, Unavailable

# Legacy corpus publication allocation. The interactive pilot cannot use it.
LIMITS = {"openai": (80, 250_000_000), "anthropic": (10, 100_000_000)}
PILOT_LIMITS = {"openai": (9, 80_000_000), "anthropic": (6, 10_000_000)}
PILOT_CASES = {
    ("engineering", "3005fba11ccaea1942dd60b7cd88205abf6ed0334e440b8057b91c4f1495e080"): "L1",
    ("manager", "10784504a6ede8e5c6be32b56a301c3b7a402c6a674088da8006a0c742e70b70"): "L2",
    ("auditor", "f4304e9cb29b50182f90449744875af60e5289b6344ab500ac22e9ab935ab142"): "L3",
}
APPROVAL_ENV = "GOVERNED_RAG_COMPLETION_APPROVAL_SHA256"
MAX_QUESTION_BYTES = 360


def pilot_case(role, question):
    raw = question.encode("utf-8")
    return PILOT_CASES.get((role, hashlib.sha256(raw).hexdigest())) if 0 < len(raw) <= MAX_QUESTION_BYTES else None


def approval():
    digest = os.getenv(APPROVAL_ENV, "")
    path = OP07_RUNTIME / "completion-approval.json"
    try:
        if (RELEASE_MODE or not re.fullmatch(r"[0-9a-f]{64}", digest) or path.resolve() != path
                or not path.is_file() or path.stat().st_size > 2048):
            raise ValueError
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError
        grant = json.loads(raw)
        if (set(grant) != {"operation", "starts_at", "expires_at", "history_sha256"}
                or grant["operation"] != "completion-v1" or not re.fullmatch(r"[0-9a-f]{64}", grant["history_sha256"])):
            raise ValueError
        start, end = (datetime.fromisoformat(grant[field]) for field in ("starts_at", "expires_at"))
        if (start.tzinfo is None or end.tzinfo is None or not start <= datetime.now(timezone.utc) < end):
            raise ValueError
        return grant
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        raise Unavailable("Hosted research approval unavailable.") from None


def key_path(provider):
    root = OP07_RUNTIME.parent / ".secrets"
    file = root / f"{provider}.key"
    if file.resolve() != file or not file.is_file() or not 1 <= file.stat().st_size <= 512:
        raise Unavailable("Approved private provider key file unavailable.")
    return file


def load_key(provider):
    try:
        value = key_path(provider).read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        raise Unavailable("Private provider key unavailable.") from None
    if not value or any(c.isspace() for c in value):
        raise Unavailable("Invalid private provider key format.")
    return value


def enabled():
    try:
        approval()
        return True
    except Unavailable:
        return False


def ledger():
    if RELEASE_MODE or os.getenv("OP08_APPROVED") != "1" or os.getenv(APPROVAL_ENV):
        raise Unavailable("Operation 08 hosted approval is disabled.")
    for provider in LIMITS:
        key_path(provider)
    return Ledger(OP07_RUNTIME / "provider-ledger.sqlite", LIMITS, operation="op08")


def claim_case(path, case, expected_history):
    # mode=rw prevents starting a fresh accounting history after state loss.
    if case not in PILOT_CASES.values() or path.resolve() != path:
        raise Unavailable("Invalid research admission.")
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        history = conn.execute("SELECT * FROM calls WHERE operation != 'completion-v1' ORDER BY id").fetchall()
        digest = hashlib.sha256(json.dumps(history, separators=(",", ":")).encode()).hexdigest()
        if not history or digest != expected_history:
            raise Unavailable("Cumulative ledger history differs from the approved handoff.")
        conn.execute("CREATE TABLE IF NOT EXISTS completion_v1_cases(case_id TEXT PRIMARY KEY)")
        try:
            conn.execute("INSERT INTO completion_v1_cases VALUES(?)", (case,))
        except sqlite3.IntegrityError:
            raise Unavailable("Research case has already been admitted.") from None


class ResearchProvider(Provider):
    def __init__(self, actor, generation, case):
        self.actor = actor
        self.generation = generation
        self.pin = os.getenv(APPROVAL_ENV)
        grant = approval()
        for provider in PILOT_LIMITS:
            key_path(provider)
        path = OP07_RUNTIME / "provider-ledger.sqlite"
        claim_case(path, case, grant["history_sha256"])
        super().__init__(Ledger(path, PILOT_LIMITS, operation="completion-v1"), "interactive", load_key)

    def _before_send(self, deadline):
        if os.getenv(APPROVAL_ENV) != self.pin:
            raise Unavailable("Research approval changed.")
        approval()
        try:
            Catalog().release_lock(self.actor, self.generation).close()
        except Rejected:
            raise Unavailable("Research snapshot invalidated before provider admission.") from None
        super()._before_send(deadline)
