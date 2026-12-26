"""Release remediation checks using disposable catalog state."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.main import app
from enterprise.api import Mutation, mutation_source
from enterprise.catalog import Catalog, RUNTIME, hash_bytes


class ReleaseRemediationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(dir=RUNTIME)
        self.addCleanup(directory.cleanup)
        self.catalog = Catalog(Path(directory.name) / "catalog.sqlite")
        self.catalog.initialize()

    def mint(self, name, role):
        token = self.catalog.rotate("op08-" + name, role)
        return token, self.catalog.authenticate(hash_bytes(token.encode()))

    def test_denial_audit_is_bounded_under_concurrent_catalog_access(self):
        actors = [self.mint(f"public-{index}", "public")[1] for index in range(8)]
        admin = self.mint("admin-test", "admin")[1]
        reopened = Catalog(self.catalog.file)
        with patch("enterprise.catalog.time.time", return_value=time.time()):
            for index in range(5):
                self.catalog.audit_denied_mutation(actors[0], f"single-{index}")
            jobs = [(actor, f"parallel-{index}-{repeat}") for index, actor in enumerate(actors)
                    for repeat in range(3)]
            with ThreadPoolExecutor(max_workers=6) as pool:
                for future in [pool.submit(reopened.audit_denied_mutation, actor, request_id)
                               for actor, request_id in jobs]:
                    future.result(timeout=8)
            with patch.object(reopened, "transaction", wraps=reopened.transaction) as transaction:
                reopened.audit_denied_mutation(actors[-1], "saturated")
                transaction.assert_called_once_with()
            self.catalog.rate(admin, "mutation", 1, 1)
        with self.catalog.transaction() as db:
            recorded = dict(db.execute("""SELECT actor, count(*) FROM mutations
                                          WHERE reason='operation-not-permitted' GROUP BY actor"""))
        self.assertEqual(sum(recorded.values()), 12)
        self.assertEqual(recorded[actors[0].subject], 2)
        self.assertTrue(all(count <= 2 for count in recorded.values()))

    def test_denial_sample_retention_preserves_other_audit_history(self):
        _, actor = self.mint("public-test", "public")
        with self.catalog.transaction(write=True) as db:
            self.catalog.audit(db, actor.subject, actor.role, "historical", "invalid-request",
                               result="rejected", reason="operation-not-permitted")
            for index in range(512):
                self.catalog.audit(db, actor.subject, actor.role, f"sample-{index}", "mutation-denied",
                                   result="rejected", reason="operation-not-permitted")
        self.catalog.audit_denied_mutation(actor, "newest")
        with self.catalog.transaction() as db:
            requests = {row[0] for row in db.execute("SELECT request_id FROM mutations")}
        self.assertIn("historical", requests)
        self.assertIn("newest", requests)
        self.assertNotIn("sample-0", requests)
        self.assertEqual(sum(name.startswith("sample-") or name == "newest" for name in requests), 512)

    def test_unavailable_denial_audit_preserves_forbidden_response(self):
        token, _ = self.mint("public-test", "public")
        with patch("enterprise.catalog.DATABASE", self.catalog.file), \
             patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}), \
             patch.object(Catalog, "audit_denied_mutation", side_effect=sqlite3.OperationalError("locked")):
            response = TestClient(app).post("/catalog", content=b"unused",
                                           headers={"Authorization": "Bearer " + token})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "operation-not-permitted"})

    def test_catalog_uses_policy_utc_date_for_omitted_effective_date(self):
        payload = Mutation(operation="create", filename="fixture.txt", title="Synthetic fixture",
                           authority="public", content_b64=base64.b64encode(b"First paragraph").decode())
        with patch("enterprise.api.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 3, 23, 45, tzinfo=timezone.utc)
            self.assertEqual(mutation_source(payload).effective, "2026-12-03")
            clock.now.assert_called_once_with(timezone.utc)
        explicit = payload.model_copy(update={"effective": "2026-12-04"})
        self.assertEqual(mutation_source(explicit).effective, "2026-12-04")

    def test_catalog_reports_distinct_capacity_stale_and_missing_reasons(self):
        token, _ = self.mint("admin-test", "admin")
        headers = {"Authorization": "Bearer " + token}
        client = TestClient(app)
        doc = {"filename": "fixture.txt", "title": "Synthetic fixture", "authority": "public"}
        with patch("enterprise.catalog.DATABASE", self.catalog.file), \
             patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}), \
             patch("enterprise.catalog.MAX_ACTIVE_CHUNKS", 1):
            created = client.post("/catalog", headers=headers, json={"operation": "create", **doc,
                                  "content_b64": base64.b64encode(b"First paragraph").decode()})
            self.assertEqual(created.status_code, 200)
            target = {key: created.json()[key] for key in ("document_id", "version_id")}
            payload = {"operation": "replace", **doc, **target,
                       "content_b64": base64.b64encode(b"First paragraph\n\nSecond paragraph").decode()}
            for parameters, code, detail in (
                ({}, 409, "active-catalog-capacity"),
                ({"version_id": "0" * 32}, 409, "version-precondition-failed"),
                ({"document_id": "0" * 32}, 404, "document-not-found"),
            ):
                response = client.post("/catalog", headers=headers, json=payload | parameters)
                self.assertEqual(response.status_code, code)
                self.assertEqual(response.json()["detail"], detail)
            active = client.get("/catalog", headers=headers).json()["documents"]
            self.assertEqual([(row["document_id"], row["version_id"]) for row in active],
                             [(target["document_id"], target["version_id"])])
