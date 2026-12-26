"""Mocked provider tests. No test invokes a live inference API."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import research
from api.auth import Principal, require_principal
from api.main import app
from evidence_fixtures import QUESTION, VALID, sample
from hosted_generation import DraftRejected, HostedSettings, InteractiveGenerator, MODEL, SYNTHETIC_CORPUS, _request, _reserve, hosted_draft
from models import RetrievalResult
from answer_generator import AnswerGenerator
from query import run_query


class HostedAdapterTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.settings = HostedSettings("mock-provider-key", self.directory / "ledger.sqlite", 3, 25)
        self.document = sample("mock-source", "Gauge limit: 10 kg", **VALID, corpus_version=SYNTHETIC_CORPUS)

    def response(self, value="Gauge limit: 10 kg", citation=1):
        return SimpleNamespace(
            model=MODEL, status="completed", usage=SimpleNamespace(input_tokens=520, output_tokens=42),
            output_text=json.dumps({"claims": [{"citation": citation, "excerpt": value}]}),
        )

    def query(self, document):
        vector = Mock()
        vector.retrieve.return_value = RetrievalResult(QUESTION, "public", [document], 1, 1, 1, 1, 1, 1, 1, 1)
        vector.evidence_context.return_value = [document]
        with patch.object(HostedSettings, "from_environment", return_value=self.settings):
            return run_query(QUESTION, "demo-public", "public", store=vector, audit=Mock(),
                             generator=InteractiveGenerator(AnswerGenerator(governed=True)))

    def test_disabled_mode_does_not_read_key_or_send(self):
        with patch.dict(os.environ, {"GOVERNED_RAG_INFERENCE": "local"}, clear=True), patch("hosted_generation._request") as request:
            result = InteractiveGenerator(AnswerGenerator(governed=True)).generate(QUESTION, [self.document])
        request.assert_not_called()
        self.assertEqual(result.model_name, "extractive-governed")

    def test_enabled_without_approval_or_credentials_stays_local(self):
        values = {"GOVERNED_RAG_INFERENCE": "openai", "GOVERNED_RAG_HOSTED_MODEL": MODEL}
        with patch.dict(os.environ, values, clear=True):
            self.assertIsNone(HostedSettings.from_environment())
        with patch.dict(os.environ, {**values, "GOVERNED_RAG_HOSTED_APPROVED": "1"}, clear=True):
            self.assertIsNone(HostedSettings.from_environment())

    def test_explicit_settings_read_private_key(self):
        key = self.directory / "provider.key"
        key.write_text("mock-provider-key", encoding="utf-8")
        values = {
            "GOVERNED_RAG_INFERENCE": "openai", "GOVERNED_RAG_HOSTED_MODEL": MODEL,
            "GOVERNED_RAG_HOSTED_APPROVED": "1", "GOVERNED_RAG_OPENAI_KEY_FILE": str(key),
            "GOVERNED_RAG_HOSTED_LEDGER": str(self.settings.ledger),
            "GOVERNED_RAG_HOSTED_REQUESTS": "3", "GOVERNED_RAG_HOSTED_BUDGET_CENTS": "25",
        }
        with patch.dict(os.environ, values, clear=True):
            settings = HostedSettings.from_environment()
            self.assertIsNotNone(settings)
            self.assertFalse("mock-provider-key" in repr(settings))
            os.environ["GOVERNED_RAG_HOSTED_BUDGET_CENTS"] = "26"
            self.assertIsNone(HostedSettings.from_environment())

    def test_mock_valid_draft_and_usage_are_recorded(self):
        with patch("hosted_generation._request", return_value=self.response()) as call:
            result = self.query(self.document)
        self.assertEqual(result.final_decision.value, "answer")
        self.assertEqual(result.generated_answer.model_name, MODEL)
        self.assertEqual(result.generated_answer.prompt_tokens, 520)
        payload = json.loads(call.call_args.args[1])
        self.assertEqual(payload, [{"citation": 1, "excerpt": "Gauge limit: 10 kg"}])
        with closing(sqlite3.connect(self.settings.ledger)) as connection:
            self.assertEqual(connection.execute("SELECT cost, input, output FROM requests").fetchone(), (579000, 520, 42))

    def test_sdk_request_configuration_is_mocked(self):
        with patch("openai.OpenAI") as sdk:
            client = sdk.return_value.__enter__.return_value
            _request("mock-provider-key", "[]", {"type": "object"})
        self.assertEqual(sdk.call_args.kwargs["max_retries"], 0)
        params = client.responses.create.call_args.kwargs
        self.assertEqual(params["model"], MODEL)
        self.assertEqual(params["max_output_tokens"], 512)
        self.assertIs(params["store"], False)
        self.assertEqual(params["tools"], [])
        self.assertTrue(params["text"]["format"]["strict"])

    def test_unauthorized_data_never_reaches_provider(self):
        restricted = sample("private", "Gauge limit: 19 kg", authority="financial", **VALID, corpus_version=SYNTHETIC_CORPUS)
        with patch("hosted_generation._request") as request:
            result = self.query(restricted)
        request.assert_not_called()
        self.assertEqual(result.reason_code, "authorization_denied")

    def test_nonapproved_corpus_is_local(self):
        self.document.metadata.extra.pop("corpus_version")
        with patch("hosted_generation._request") as request:
            self.assertIsNone(hosted_draft([self.document], self.settings))
        request.assert_not_called()

    def test_malformed_response_cannot_release(self):
        response = self.response()
        response.output_text = "not a structured answer"
        with patch("hosted_generation._request", return_value=response):
            result = self.query(self.document)
        self.assertEqual(result.final_decision.value, "flag")
        self.assertEqual(result.reason_code, "verification_uncertain")
        self.assertIsNone(result.generated_answer)

    def test_unsupported_provider_claim_is_withheld(self):
        with patch("hosted_generation._request", return_value=self.response("Gauge limit: 19 kg")):
            result = self.query(self.document)
        self.assertEqual(result.final_decision.value, "refuse")
        self.assertEqual(result.reason_code, "contradicted_claim")
        self.assertNotIn("19 kg", result.response_text)

    def test_fabricated_citation_is_rejected(self):
        with patch("hosted_generation._request", return_value=self.response(citation=42)):
            with self.assertRaises(DraftRejected):
                hosted_draft([self.document], self.settings)

    def test_timeout_and_provider_error_fallback_and_consume_reservation(self):
        with patch("hosted_generation._request", side_effect=[TimeoutError(), RuntimeError()]) as request:
            for _ in range(2):
                self.assertEqual(self.query(self.document).generated_answer.model_name, "extractive-governed")
        self.assertEqual(request.call_count, 2)
        with closing(sqlite3.connect(self.settings.ledger)) as connection:
            count, charged = connection.execute("SELECT count(*), sum(cost) FROM requests").fetchone()
        self.assertEqual(count, 2)
        self.assertGreater(charged, 0)

    def test_estimated_budget_is_checked_before_provider(self):
        tight = HostedSettings(self.settings.key, self.settings.ledger, 3, 1)
        self.assertIsNotNone(_reserve(tight, 10_000_000))
        with patch("hosted_generation._request") as request:
            self.assertIsNone(hosted_draft([self.document], tight))
        request.assert_not_called()

    def test_request_limit_persists_across_adapter_instances(self):
        tight = HostedSettings(self.settings.key, self.settings.ledger, 1, 25)
        with patch("hosted_generation._request", return_value=self.response()) as request:
            self.assertIsNotNone(hosted_draft([self.document], tight))
            self.assertIsNone(hosted_draft([self.document], tight))
        request.assert_called_once()


class ResearchAccessTests(TestCase):
    def setUp(self):
        self.addCleanup(app.dependency_overrides.pop, require_principal, None)

    def call(self, role):
        app.dependency_overrides[require_principal] = lambda: Principal("demo-test", role)
        with patch.object(research, "research_projection", return_value={"cases": 40}) as project:
            response = TestClient(app).get("/research-summary")
        return response, project

    def test_public_cannot_access_or_read_research_artifacts(self):
        response, project = self.call("public")
        self.assertEqual(response.status_code, 403)
        project.assert_not_called()

    def test_existing_auditor_and_admin_roles_can_read_projection(self):
        for role in ("auditor", "admin"):
            response, project = self.call(role)
            self.assertEqual(response.json(), {"cases": 40})
            project.assert_called_once()

    def test_artifact_digest_mismatch_fails_closed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "test.json"
            exact = b'{"value": 1}'
            path.write_bytes(exact)
            with patch.dict(research.ARTIFACTS, {"test.json": hashlib.sha256(exact).hexdigest()}):
                self.assertEqual(research._read(root, "test.json"), {"value": 1})
                path.write_bytes(b'{"value": 2}')
                with self.assertRaises(ValueError):
                    research._read(root, "test.json")