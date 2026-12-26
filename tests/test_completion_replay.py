"""Offline engineering replay boundaries on disposable accounting history."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from enterprise.corpus import INTEGRATION_PATH
from enterprise.hosting import PILOT_LIMITS, claim_case, pilot_case
from modern_rag.providers import EMBED, GENERATE, VERIFY, MODELS, Ledger, Unavailable


class ReplayBounds(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "ledger.sqlite"
        old = Ledger(self.path, {"anthropic": (1, 10_000_000)})
        # Leave an unresolved reservation in historical accounting.
        old.reserve(MODELS[VERIFY], "verification", "development", 100, 768)
        with old.connection() as db:
            history = db.execute("SELECT * FROM calls ORDER BY id").fetchall()
        self.digest = hashlib.sha256(json.dumps(history, separators=(",", ":")).encode()).hexdigest()
        self.ledger = Ledger(self.path, PILOT_LIMITS, operation="completion-v1")

    def test_admission_survives_restart_and_rejects_unapproved_history(self):
        cases = json.loads(INTEGRATION_PATH.read_bytes())["cases"]
        for case in cases:
            disposition = pilot_case(case["role"], case["query"])
            self.assertEqual(disposition, None if case["id"] == "L4" else case["id"])
            self.assertIsNone(pilot_case("public", case["query"]))
            self.assertIsNone(pilot_case(case["role"], case["query"] + " "))
        with self.assertRaises(Unavailable):
            claim_case(self.path, "L1", "0" * 64)
        claim_case(self.path, "L1", self.digest)
        with self.assertRaises(Unavailable):
            claim_case(self.path, "L1", self.digest)

    def test_gross_tokens_and_counts_remain_bounded_after_reconciliation(self):
        for name, phase, incoming, outgoing in [
            (EMBED, "index_embedding", 1128, 0), (EMBED, "query_embedding", 1129, 0),
            (GENERATE, "assessment", 12289, 768), (VERIFY, "verification", 12288, 769),
        ]:
            with self.assertRaises(Unavailable):
                self.ledger.reserve(MODELS[name], phase, "interactive", incoming, outgoing)
        totals = {"openai": [0, 0, 0], "anthropic": [0, 0, 0]}
        for name, phase, incoming, outgoing in [
            (EMBED, "query_embedding", 1128, 0), (GENERATE, "assessment", 12288, 768),
            (GENERATE, "generation", 12288, 768), (VERIFY, "verification", 12288, 768),
            (VERIFY, "repair_verification", 12288, 768),
        ]:
            model = MODELS[name]
            for _ in range(3):
                call = self.ledger.reserve(model, phase, "interactive", incoming, outgoing)
                self.ledger.complete(call, model, 1, 0, "complete")
                for i, value in enumerate((1, incoming, outgoing)):
                    totals[model.provider][i] += value
            with self.assertRaises(Unavailable):
                self.ledger.reserve(model, phase, "interactive", 1, outgoing)
        self.assertEqual(totals, {"openai": [9, 77112, 4608], "anthropic": [6, 73728, 4608]})
