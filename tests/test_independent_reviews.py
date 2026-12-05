"""Schema and agreement checks using fictitious records independent of the benchmark."""
import json
from pathlib import Path
import tempfile
import unittest

from experiments.reconcile_reviews import compare


class ReviewPacketTests(unittest.TestCase):
    def test_reordered_sources_agree_and_opposing_decisions_survive(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            paths = [folder / n for n in ("blank", "first", "second")]
            case = {"case_id": "fixture", "question": "Fixture?", "role": "public", "as_of": "2026-01-01"}
            first = {**case, "policy_permits_requested_facts": True, "sufficient": True, "answerable": True,
                     "expected_decision": "answer", "authorized_evidence": ["a", "b"], "required_facts": [],
                     "restricted_targets": [], "precedence_and_conflict": "none", "acceptable_refusal": "none",
                     "ambiguous_or_exclude": False, "rationale": "Fixture rationale.", "reviewer": "One"}
            second = {**first, "expected_decision": "unresolved", "reviewer": "Two",
                      "authorized_evidence": ["b", "a"]}
            for path, row in zip(paths, (case, first, second), strict=True):
                path.write_text(json.dumps(row), encoding="utf-8")
            report = compare(*paths)
            self.assertEqual(report["exact_field_agreement"]["authorized_evidence"], {"matching": 1, "compared": 1})
            self.assertEqual(report["moderation"][0]["differences"], {"expected_decision": ["answer", "unresolved"]})
            for change, error in (({"reviewer": " ONE "}, "Distinct"), ({"sufficient": None}, "Incomplete"),
                                  ({"question": "Changed?"}, "Changed question"), ({"case_id": "wrong"}, "inventory")):
                paths[2].write_text(json.dumps({**second, **change}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    compare(*paths)
