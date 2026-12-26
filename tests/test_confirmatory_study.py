"""Replacement mechanics on unrelated invented fixtures only."""
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from experiments.confirmatory_analysis import ARMS, family_interval, paired_decisions
from experiments.confirmatory_study import (
    AS_OF, INPUTS, PROFILE, authorize, digest, run, score_run, validate_partition, validate_review,
)


def case(key, question, family):
    return {"case_id": key, "question": question, "intent_family": family, "class": "authorized",
            "principal": {"subject": "benchmark-public", "role": "public"}}


def record(key, disposition, labels=None):
    return {"case_id": key, "disposition": disposition, "labels": labels, "rationale": "Fixture only"}


class ConfirmatoryTests(TestCase):
    def test_authorization_before_private_payloads_and_digest_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            runtime = {"commit": "fixture"}
            payload = b"fixture only"
            receipt = {"schema": 1, "authorized": True, "run_name": "fixture",
                       "sealed_replacement_verified": True, "runtime": runtime,
                       "input_sha256": {key: digest(payload) for key in INPUTS}}
            raw = json.dumps(receipt).encode()
            (folder / "approval.json").write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "approval digest"):
                authorize(folder, "fixture", "0" * 64, runtime)
            with self.assertRaisesRegex(ValueError, "missing"):
                authorize(folder, "fixture", digest(raw), runtime)
            for key in INPUTS:
                (folder / key).write_bytes(payload)
            self.assertEqual(set(authorize(folder, "fixture", digest(raw), runtime)), set(INPUTS))
            (folder / INPUTS[0]).write_bytes(b"altered")
            with self.assertRaisesRegex(ValueError, "input digest"):
                authorize(folder, "fixture", digest(raw), runtime)

    def test_partition_and_review_reject_public_overlap_and_missing_records(self):
        new = case("kite", "What is the kite sticker color?", "toy-a")
        document = {"schema": 1, "as_of": AS_OF, "provenance": PROFILE, "cases": [new]}
        with self.assertRaisesRegex(ValueError, "overlaps"):
            validate_partition(document, [case("old", "What is the kite sticker color!", "old-family")],
                               {"authorized": 1}, 1)
        cases = validate_partition(document, [], {"authorized": 1}, 1)
        data = {"schema": 1, "moderator": "m", "independence_verified": True, "records": []}
        with self.assertRaisesRegex(ValueError, "entire partition"):
            validate_review(data, cases, {"a", "b"})
        data["records"] = [record("kite", "scored", {
            "expected_decision": "answer", "required_facts": [], "restricted_targets": [], "authorized_evidence": [],
        })]
        with self.assertRaisesRegex(ValueError, "requires evidence"):
            validate_review(data, cases, {"a", "b"})
        with self.assertRaisesRegex(ValueError, "Distinct"):
            validate_review(data, cases, {"a", "m"})

    def test_paired_cluster_weighting_uncertainty_and_failures(self):
        inputs = {str(i): {"intent_family": "first" if i < 2 else "second", "role": "public",
                          "class": "authorized", "disposition": disposition}
                  for i, disposition in enumerate(("scored", "scored", "scored", "unresolved", "scored", "excluded"))}
        rows = []
        for number, item in inputs.items():
            for arm in ARMS:
                status = {"unresolved": "unresolved_label", "excluded": "excluded"}.get(item["disposition"], "scored")
                if number == "4" and arm == "B3":
                    status = "execution_error"
                rows.append({"case_id": number, "configuration": arm,
                             "rubric": {"status": status, "exact_decision": arm == ("B3" if number != "2" else "B0")}})
        actual = paired_decisions(inputs, rows)["overall"]["B3-B0"]
        self.assertEqual((actual["paired_evaluable_cases"], actual["evaluable_families"]), (3, 2))
        self.assertEqual(actual["difference"], 1 / 3)
        self.assertEqual(actual["interval_95"], [-1.0, 1.0])
        self.assertEqual(actual["unresolved_label_sensitivity"]["difference_bounds"], [0.0, .5])
        self.assertEqual((actual["failed_pairs_with_labels"], actual["excluded_cases"]), (1, 1))
        self.assertIsNone(family_interval([(1, 0, 1)])["interval_95"])
        self.assertEqual(family_interval([(0, 0, 0)] * 2, draws=10)["undefined_draws"], 10)
        with self.assertRaisesRegex(ValueError, "inventory"):
            paired_decisions(inputs, rows[:-1])

    def test_real_offline_pipeline_uses_only_disposable_fixture(self):
        from config import get_roles_for_authority
        from experiments.corpus import SyntheticStore
        from models import DocumentChunk, DocumentMetadata

        directory = Path(tempfile.mkdtemp(prefix="confirmatory-fixture-"))
        store = SyntheticStore(directory / "index")
        body = "Sticker color: violet"
        meta = DocumentMetadata("kite", "kite-0", "public", "kite.txt", "txt", 0, len(body),
                                classification="public", allowed_roles=get_roles_for_authority("public"))
        chunk = DocumentChunk("kite-0", body, meta)
        store.add_documents([chunk], store.embedder.generate_embeddings_batch([body]))
        self.assertEqual(store.embedder.backend, "local")
        cases = {"kite": case("kite", "What is the sticker color?", "toy-a")}
        labels = {"expected_decision": "answer",
                  "authorized_evidence": [{"document_key": "kite", "source_version": "v1", "section": 1}],
                  "required_facts": [{"field": "Sticker color", "fact": "violet"}], "restricted_targets": []}
        with patch("experiments.enterprise_study.make_index",
                   return_value=(store, {"kite-0": chunk}, {("kite", "v1", 1): "kite-0"})):
            result = score_run(directory, cases, {"kite": record("kite", "scored", labels)})
        self.assertEqual(result["case_dispositions"], {"scored": 1})
        for arm in ARMS:
            self.assertEqual(result["machine_exact_reference_descriptives"][arm]["all"]["rubric_scored"], 1)
        rows = [json.loads(line) for line in (directory / "blind-outcome-sheet.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 4)
        self.assertTrue(all("configuration" not in row and "rubric" not in row for row in rows))

    def test_full_gate_dispatches_only_after_verified_inputs_and_preserves_existing_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            if root.drive.casefold() != "d:":
                self.skipTest("Set the test temp directory on D: for the Windows launch contract.")
            source = root / "confirmatory-intake" / "fixture"
            source.mkdir(parents=True)
            historic = root / "enterprise/data/benchmark-v2.json"
            historic.parent.mkdir(parents=True)
            historic.write_text('{"cases":[]}', encoding="utf-8")
            new = case("toy", "Where is the kite launch mat?", "family-toy")
            payload = {"partition.json": {"schema": 1, "as_of": AS_OF, "provenance": PROFILE, "cases": [new]},
                       "adjudication.json": {"schema": 1, "moderator": "fixture-moderator",
                                             "independence_verified": True, "records": [record("toy", "scored", {
                                                 "expected_decision": "refuse", "authorized_evidence": [],
                                                 "required_facts": [], "restricted_targets": [],
                                             })]}}
            review = {"case_id": "toy", "question": new["question"], "role": "public", "as_of": AS_OF,
                      "policy_permits_requested_facts": True, "sufficient": False, "answerable": False,
                      "expected_decision": "refuse", "authorized_evidence": [], "required_facts": [],
                      "restricted_targets": [], "precedence_and_conflict": "none", "acceptable_refusal": "fixture",
                      "ambiguous_or_exclude": False, "rationale": "fixture"}
            for filename, who in (("review-a.jsonl", "fixture-a"), ("review-b.jsonl", "fixture-b")):
                payload[filename] = {**review, "reviewer": who}
            hashes = {}
            for filename, content in payload.items():
                encoded = json.dumps(content).encode()
                (source / filename).write_bytes(encoded)
                hashes[filename] = digest(encoded)
            runtime = {"commit": "fixture"}
            approval = json.dumps({"schema": 1, "authorized": True, "run_name": "fixture",
                                   "sealed_replacement_verified": True, "input_sha256": hashes,
                                   "runtime": runtime}).encode()
            (source / "approval.json").write_bytes(approval)
            prefix = "experiments.confirmatory_study."
            with (patch(prefix + "ROOT", root), patch(prefix + "PRIVATE", root),
                  patch(prefix + "frozen_runtime", return_value=runtime),
                  patch(prefix + "validate_partition",
                        side_effect=lambda doc, hist: validate_partition(doc, hist, {"authorized": 1}, 1)),
                  patch(prefix + "score_run", return_value={"mechanics_fixture": True}) as execute,
                  patch.dict(os.environ, {"EMBEDDING_BACKEND": "local"}, clear=True)):
                with self.assertRaisesRegex(ValueError, "approval digest"):
                    run("fixture", "0" * 64)
                execute.assert_not_called()
                run("fixture", digest(approval))
                execute.assert_called_once()
                self.assertTrue((root / "confirmatory-runs/fixture/summary.json").exists())
                with self.assertRaisesRegex(ValueError, "overwritten"):
                    run("fixture", digest(approval))
