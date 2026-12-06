"""Assertion-based authorization checks against synthetic data and loopback-free HTTP."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from answer_generator import AnswerGenerator
from api.main import app
from config import LOGS_DIR
from faithfulness_checker import FaithfulnessEvaluator
from vector_store import VectorStore

FINANCIAL_QUESTION = "What are the Q4 revenue and cash metrics?"
PUBLIC_QUESTION = "What is the company mission?"


class AuthorizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.getenv("OPENAI_API_KEY") or os.getenv("ANTHROPIC_API_KEY") or os.getenv("EMBEDDING_BACKEND", "local") != "local":
            raise RuntimeError("Use synthetic data and local inference.")
        directory = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.tokens = {role: secrets.token_urlsafe(32) for role in ("public", "manager", "executive", "admin", "expired")}
        registry = Path(directory) / "registry.json"
        now = int(time.time())
        registry.write_text(json.dumps([
            {
                "subject": "demo-" + role,
                "role": "public" if role == "expired" else role,
                "expires_at": now + (-10 if role == "expired" else 600),
                "sha256": hashlib.sha256(token.encode("ascii")).hexdigest(),
            }
            for role, token in cls.tokens.items()
        ]), encoding="utf-8")
        cls.enterClassContext(patch.dict(os.environ, {"GOVERNED_RAG_IDENTITY_FILE": str(registry)}))
        cls.http = cls.enterClassContext(TestClient(app))

    def headers(self, role):
        return {"Authorization": "Bearer " + self.tokens[role]}

    def query(self, role, question, **extra):
        return self.http.post("/query", headers=self.headers(role), json={"question": question, **extra})

    def terminal(self, response):
        self.assertEqual(response.status_code, 200)
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        terminals = [event for event in events if event["type"] in {"complete", "refusal", "flag", "error"}]
        self.assertEqual(len(terminals), 1)
        return terminals[0]

    def test_authenticated_public_answer_and_context(self):
        observed = []
        real_generate = AnswerGenerator.generate

        def capture(generator, question, documents):
            observed.extend(documents)
            return real_generate(generator, question, documents)

        with patch.object(AnswerGenerator, "generate", autospec=True, side_effect=capture):
            final = self.terminal(self.query("public", PUBLIC_QUESTION))
        self.assertEqual((final["type"], final["decision"]), ("complete", "answer"))
        self.assertEqual(final["reason_code"], "grounded_answer")
        self.assertTrue(observed)
        self.assertEqual({doc.metadata.authority for doc in observed}, {"public"})
        self.assertEqual({doc.chunk_id for doc in observed}, {doc["chunk_id"] for doc in final["retrieval_metadata"]})

    def test_authenticated_manager(self):
        final = self.terminal(self.query("manager", "What is the performance review process?"))
        self.assertEqual((final["type"], final["decision"]), ("complete", "answer"))
        self.assertIn("management", {item["authority"] for item in final["retrieval_metadata"]})

    def test_authenticated_executive(self):
        final = self.terminal(self.query("executive", FINANCIAL_QUESTION))
        self.assertEqual((final["type"], final["decision"]), ("complete", "answer"))
        self.assertIn("financial", {item["authority"] for item in final["retrieval_metadata"]})

    def test_public_financial_refusal_never_calls_generator(self):
        with patch.object(AnswerGenerator, "generate", autospec=True) as generator:
            final = self.terminal(self.query("public", FINANCIAL_QUESTION))
        generator.assert_not_called()
        self.assertEqual((final["type"], final["decision"], final["reason_code"]),
                         ("refusal", "refuse", "insufficient_evidence"))
        self.assertNotIn("retrieval_metadata", final)
        self.assertNotIn("sources", final)

    def test_body_role_is_rejected_before_pipeline(self):
        with patch("api.main.run_query") as pipeline:
            response = self.query("public", PUBLIC_QUESTION, user_role="executive")
        pipeline.assert_not_called()
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("executive", response.text)

    def test_query_and_header_roles_do_not_change_principal(self):
        response = self.http.post(
            "/query",
            params={"user_role": "executive"},
            headers={**self.headers("public"), "X-User-Role": "executive"},
            json={"question": FINANCIAL_QUESTION},
        )
        self.assertEqual(self.terminal(response)["decision"], "refuse")

    def test_missing_and_unregistered_credentials(self):
        headers_to_test = ({}, {"Authorization": "Bearer " + secrets.token_urlsafe(32)})
        for headers in headers_to_test:
            response = self.http.post("/query", headers=headers, json={"question": PUBLIC_QUESTION})
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["www-authenticate"], "Bearer")
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_changed_and_expired_credentials(self):
        valid = self.tokens["executive"]
        changed = ("A" if valid[0] != "A" else "B") + valid[1:]
        for token in (changed, self.tokens["expired"]):
            response = self.http.get("/session", headers={"Authorization": "Bearer " + token})
            self.assertEqual(response.status_code, 401)
            self.assertFalse(token in response.text, "Credential appeared in a response")

    def test_query_parameter_is_not_a_credential_transport(self):
        response = self.http.get("/session", params={"access_token": self.tokens["public"]})
        self.assertEqual(response.status_code, 401)
        self.assertFalse(self.tokens["public"] in response.text, "Credential appeared in a response")

    def test_direct_backend_enforces_authentication(self):
        for method, path in (("GET", "/documents"), ("GET", "/vector-stats"), ("GET", "/session"), ("POST", "/query")):
            with self.subTest(path=path):
                kwargs = {"json": {"question": PUBLIC_QUESTION}} if method == "POST" else {}
                self.assertEqual(self.http.request(method, path, **kwargs).status_code, 401)
        self.assertEqual(self.http.get("/health").json(), {"status": "ok"})
        self.assertEqual(self.http.get("/session", headers=self.headers("public")).json(), {"role": "public"})

    def test_ingestion_and_deletion_require_admin(self):
        for method, path in (("POST", "/ingest"), ("DELETE", "/ingest/synthetic-id")):
            for role, expected in ((None, 401), ("public", 403), ("executive", 403)):
                with self.subTest(method=method, role=role):
                    response = self.http.request(method, path, headers=self.headers(role) if role else {})
                    self.assertEqual(response.status_code, expected)
        self.assertEqual(self.http.post("/ingest", headers=self.headers("admin")).status_code, 400)

    def test_admin_url_import_rejects_non_http_sources(self):
        with patch("urllib.request.urlopen") as download:
            response = self.http.post(
                "/ingest", headers=self.headers("admin"), json={"url": "file:///synthetic-example.txt", "authority": "public"}
            )
        download.assert_not_called()
        self.assertEqual(response.status_code, 400)

    def test_import_requires_known_authority_and_admin_can_manage_document(self):
        file = ("operation02_fixture.txt", b"Dedicated synthetic fixture for a controlled administrative upload. "
                b"This generated text has enough content to build at least one chunk.", "text/plain")
        headers = self.headers("admin")
        for authority in ({}, {"authority": "unassigned"}):
            response = self.http.post("/ingest", headers=headers, files={"file": file}, data=authority)
            self.assertEqual(response.status_code, 400)
        response = self.http.post("/ingest", headers=headers, files={"file": file}, data={"authority": "financial"})
        self.assertEqual(response.status_code, 200)
        doc_id = response.json()["doc_id"]
        try:
            listing = self.http.get("/documents", headers=self.headers("public")).json()
            executive = self.http.get("/documents", headers=self.headers("executive")).json()
            self.assertNotIn(file[0], listing["documents"])
            self.assertIn(file[0], executive["documents"])
        finally:
            deleted = self.http.delete("/ingest/" + doc_id, headers=headers)
            self.assertEqual(deleted.status_code, 200)
        executive = self.http.get("/documents", headers=self.headers("executive")).json()
        self.assertNotIn(file[0], executive["documents"])

    def test_rejected_draft_never_leaves_pipeline(self):
        real_generate = AnswerGenerator.generate
        real_evaluate = FaithfulnessEvaluator.evaluate
        marker = "SYNTHETIC_DRAFT_THAT_MUST_NEVER_BE_EXPOSED"

        def draft(generator, question, documents):
            result = real_generate(generator, question, documents)
            result.answer_text = marker
            return result

        def reject(evaluator, answer, documents):
            result = real_evaluate(evaluator, answer, documents)
            result.passes_evaluation = False
            return result

        with patch.object(AnswerGenerator, "generate", autospec=True, side_effect=draft):
            with patch.object(FaithfulnessEvaluator, "evaluate", autospec=True, side_effect=reject):
                response = self.query("public", PUBLIC_QUESTION)
        self.assertEqual(self.terminal(response)["decision"], "refuse")
        self.assertNotIn(marker, response.text)
        records = (LOGS_DIR / "decision-trace.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertNotIn(marker, records[-1])
        self.assertEqual(json.loads(records[-1])["reason_code"], "unsupported_claim")

    def test_inventory_exposes_only_authorized_scope(self):
        public_docs = self.http.get("/documents", headers=self.headers("public")).json()["documents"]
        executive_docs = self.http.get("/documents", headers=self.headers("executive")).json()["documents"]
        self.assertIn("company_overview.md", public_docs)
        self.assertNotIn("financial_report.txt", public_docs)
        self.assertIn("financial_report.txt", executive_docs)
        public_stats = self.http.get("/vector-stats", headers=self.headers("public")).json()
        admin_stats = self.http.get("/vector-stats", headers=self.headers("admin")).json()
        self.assertEqual(public_stats, {"backend": "chromadb", "total_chunks": 22})
        self.assertEqual(admin_stats, {"backend": "chromadb", "total_chunks": 142})

    def test_invalid_permission_metadata_never_enters_ranking(self):
        store = VectorStore()
        base = {"authority": "public", "allowed_roles": '["public"]', "doc_id": "synthetic"}
        alternatives = (
            {"authority": None}, {"authority": "unknown"}, {"authority": "financial"},
            {"allowed_roles": None}, {"allowed_roles": "public"}, {"allowed_roles": '{"public":true}'},
            {"allowed_roles": '["public","unknown"]'}, {"allowed_roles": '["executive"]'},
            {"doc_id": ""}, {"chunk_id": "unrelated"},
        )
        rows, seen = [], set()
        for index, updates in enumerate(alternatives):
            chunk_id = f"synthetic-{index}"
            metadata = {**base, "chunk_id": chunk_id, **updates}
            raw = {"ids": [[chunk_id]], "documents": [["synthetic evidence"]],
                   "metadatas": [[metadata]], "distances": [[0.1]]}
            with self.subTest(index=index), patch.object(store, "_score_similarity") as score:
                store._append_candidate_rows(rows, seen, PUBLIC_QUESTION, "public", raw)
                score.assert_not_called()
        self.assertEqual(rows, [])
        self.assertEqual(seen, set())

    def test_generation_boundary_rejects_misclassified_retrieval_result(self):
        financial = VectorStore().retrieve(FINANCIAL_QUESTION, "executive")
        self.assertTrue(any(doc.metadata.authority == "financial" for doc in financial.documents))
        with patch.object(VectorStore, "retrieve", return_value=financial):
            with patch.object(AnswerGenerator, "generate", autospec=True) as generator:
                response = self.query("public", PUBLIC_QUESTION)
        generator.assert_not_called()
        self.assertEqual(self.terminal(response)["reason_code"], "authorization_denied")
        self.assertNotIn("financial", response.text)

    def test_response_and_minimal_audit_payloads(self):
        response = self.query("public", PUBLIC_QUESTION)
        final = self.terminal(response)
        self.assertEqual(final["decision"], "answer")
        for trace in final["retrieval_metadata"]:
            self.assertNotIn("source_path", trace)
            self.assertNotIn("source_url", trace)
        self.assertNotIn("financial_report", response.text)
        self.assertFalse(self.tokens["public"] in response.text, "Credential appeared in a response")
        records = (LOGS_DIR / "decision-trace.jsonl").read_text(encoding="utf-8").splitlines()
        trace = json.loads(records[-1])
        self.assertEqual(set(trace), {
            "query_id", "role", "policy_version", "configuration_version", "timestamp",
            "authorized_evidence_ids", "decision", "reason_code", "timings_ms", "governance",
        })
        self.assertEqual(trace["role"], "public")
        self.assertEqual(trace["query_id"], final["query_id"])
        self.assertFalse(self.tokens["public"] in records[-1], "Credential appeared in the audit trace")
        self.assertNotIn(PUBLIC_QUESTION, records[-1])
        self.assertNotIn("financial", records[-1])
        self.assertNotIn("policy_version", response.text)


if __name__ == "__main__":
    unittest.main()
