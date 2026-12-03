"""Fixed synthetic egress gate, using the existing metered transport ledger."""
import os

from config import RELEASE_MODE
from enterprise.catalog import Catalog, Rejected
from modern_rag.providers import Ledger, Provider, RUNTIME as OP07_RUNTIME, Unavailable

LIMITS = {"openai": (80, 250_000_000), "anthropic": (10, 100_000_000)}
MAX_QUESTION_BYTES = 360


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
    return not RELEASE_MODE and os.getenv("OP08_APPROVED") == "1"


def ledger():
    if not enabled():
        raise Unavailable("Operation 08 hosted approval is disabled.")
    for provider in LIMITS:
        key_path(provider)
    return Ledger(OP07_RUNTIME / "provider-ledger.sqlite", LIMITS, operation="op08")


class ResearchProvider(Provider):
    def __init__(self, actor, generation):
        self.actor = actor
        self.generation = generation
        super().__init__(ledger(), "interactive", load_key)

    def _call(self, model, phase, payload_size, max_output, invoke):
        def admitted(key, measured):
            try:
                guard = Catalog().release_lock(self.actor, self.generation)
                guard.close()
            except Rejected:
                raise Unavailable("Research snapshot invalidated before provider admission.") from None
            if self.deadline_expired():
                raise Unavailable("Research request expired before provider admission.")
            return invoke(key, measured)
        return super()._call(model, phase, payload_size, max_output, admitted)
