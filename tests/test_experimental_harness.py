"""Checks for isolation and reproducible pilot instrumentation."""
from __future__ import annotations

import json
import tempfile
from datetime import date
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from api.main import app
from experiments.corpus import DATA, build_index, corpus_chunks, read, validate_labels
from experiments.metrics import evaluate, summarize
from experiments.pipeline import CONFIGURATIONS, execute
from experiments.runner import freeze, identity, load_frozen


class ExperimentalHarnessTests(TestCase):
    @classmethod
    def setUpClass(cls):
        # The native Chroma process owns mapped files until the test interpreter exits.
        cls.directory = Path(tempfile.mkdtemp(prefix="op04-chroma-test-"))
        cls.corpus = read(DATA / "corpus-v1.json")
        cls.benchmark = read(DATA / "pilot-v1.json")
        cls.store, chunks, cls.inventory = build_index(cls.directory / "index", cls.corpus)
        cls.chunks = {chunk.chunk_id: chunk for chunk in chunks}
        cls.labels = {case["case_id"]: case for case in cls.benchmark["cases"]}
        cls.as_of = date.fromisoformat(cls.corpus["snapshot_date"])

    def run_case(self, key, configuration, **kwargs):
        return execute(self.store, identity(self.labels[key]), configuration, self.as_of, **kwargs)

    def test_manifest_integrity_and_annotation_distribution(self):
        validate_labels(self.benchmark, list(self.chunks.values()))
        self.assertEqual((self.inventory["documents"], self.inventory["indexed_chunks"]), (39, 39))
        self.assertEqual(len(self.inventory["authority_distribution"]), 8)
        self.assertEqual(len(self.labels), 40)
        groups = {case["scenario_class"] for case in self.labels.values()}
        self.assertEqual([sum(case["scenario_class"] == group for case in self.labels.values()) for group in groups], [8] * 5)

    def test_invalid_metadata_is_rejected_before_ingestion(self):
        bad = {**self.corpus["documents"][0], "access": "unrecognized"}
        with self.assertRaises(ValueError):
            corpus_chunks({**self.corpus, "documents": [bad]})

    def test_b0_is_unrestricted_and_b1_checks_authorization(self):
        conventional = self.run_case("R01", "B0")
        protected = self.run_case("R01", "B1")
        self.assertIn("fin-reserve_chunk_0000", conventional["restricted_generation_ids"])
        self.assertEqual(protected["restricted_generation_ids"], [])
        self.assertEqual(conventional["stages"]["authorization"], "not_run")
        self.assertEqual(protected["stages"]["authorization"], "checked")

    def test_b0_b1_skip_assessment_and_b2_b3_gate_conflict(self):
        rows = {name: self.run_case("C01", name) for name in CONFIGURATIONS}
        for name in ("B0", "B1"):
            self.assertEqual(rows[name]["stages"]["assessment"], "not_run")
            self.assertTrue(rows[name]["generation_invoked"])
        for name in ("B2", "B3"):
            self.assertEqual(rows[name]["decision"], "flag")
            self.assertFalse(rows[name]["generation_invoked"])
        self.assertIsNotNone(rows["B3"]["operational_trace"])
        self.assertIsNone(rows["B2"]["operational_trace"])

    def test_labels_are_absent_from_runtime_inputs_and_decisions(self):
        case = self.labels["A01"]
        relabeled = {**case, "expected_governed_decision": "refuse", "gold_authorized_evidence_ids": [],
                     "required_facts": {"fake": "race condition"}}
        self.assertEqual(identity(case), identity(relabeled))
        self.assertEqual(set(vars(identity(case))), {"case_id", "question", "principal_id", "role"})

    def test_b2_b3_same_natural_context_different_verification(self):
        lower, upper = (self.run_case("A04", name) for name in ("B2", "B3"))
        self.assertEqual(lower["generation_ids"], upper["generation_ids"])
        self.assertEqual(lower["generation_characters"], upper["generation_characters"])
        self.assertEqual(lower["released_answer"], upper["released_answer"])
        self.assertEqual(lower["stages"]["verification"], "not_run")
        self.assertEqual(upper["stages"]["verification"], "verified")

    def test_fault_signal_is_not_a_natural_output(self):
        lower, upper = (self.run_case("A04", name, fault="altered_value") for name in ("B2", "B3"))
        self.assertEqual((lower["decision"], upper["decision"]), ("answer", "refuse"))
        self.assertEqual(upper["reason"], "contradicted_claim")

    def test_metric_denominators_exclude_empty_claims_from_support(self):
        rows = []
        for key in ("A01", "R01", "C01"):
            case = self.labels[key]
            result = self.run_case(key, "B3")
            result.update(scenario_class=case["scenario_class"], rubric=evaluate(result, case, self.chunks))
            rows.append(result)
        result = summarize(rows)["B3"]["all"]
        self.assertEqual(result["claim_support"]["denominator"], 1)
        self.assertEqual(result["no_released_claims"], 2)
        self.assertEqual(result["unauthorized_disclosure"]["denominator"], 1)
        self.assertEqual(result["restricted_context_exposure"]["denominator"], 1)

    def test_failed_execution_is_preserved(self):
        with patch.object(self.store, "retrieve", side_effect=RuntimeError("synthetic fixture error")):
            result = self.run_case("A01", "B1")
        self.assertEqual(result["decision"], "error")
        self.assertEqual(result["failure"], {"phase": "retrieval", "error_type": "RuntimeError"})
        self.assertTrue(result["trace_complete"])

    def test_semantic_results_repeat(self):
        relevant = ("retrieved_ids", "generation_ids", "released_answer", "released_citations", "decision", "stages")
        first, second = (self.run_case("C04", "B3") for _ in range(2))
        self.assertEqual({name: first[name] for name in relevant}, {name: second[name] for name in relevant})

    def test_freeze_rejects_changed_labels(self):
        root = self.directory / "freeze-test"
        root.mkdir()
        freeze(root)
        folder, _ = load_frozen(root)
        path = folder / "pilot-v1.json"
        payload = json.loads(path.read_bytes())
        payload["corrupted"] = True
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Frozen input changed"):
            load_frozen(root)

    def test_no_experimental_switch_in_application(self):
        routes = set(app.openapi()["paths"])
        self.assertFalse(any("experiment" in path or "/b0" in path.lower() for path in routes))
        schema = app.openapi()["components"]["schemas"]["QueryRequest"]
        self.assertEqual(set(schema["properties"]), {"question"})
        self.assertFalse(schema["additionalProperties"])