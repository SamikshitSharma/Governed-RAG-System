"""PUBLIC-DEMO functional demonstration suite for the authentic public corpus profile.

Application-integration checks only (not confirmatory research). The corpus is the GOV.UK-published UK Government
Functional Standards collection (Open Government Licence v3.0); its access classes are a simulated overlay.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from enterprise import public_corpus
from enterprise.catalog import APPROVED_PROVENANCE, Catalog, Rejected, hash_bytes


def frames(text):
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


class PublicCorpusDemonstration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "public-catalog.sqlite"
        cls.catalog = Catalog(cls.db)
        cls.catalog.initialize()
        cls.publication = public_corpus.publish(cls.catalog)
        cls.tokens = {role: cls.catalog.rotate(f"op08-public-{role}", role)
                      for role in ("public", "employee", "engineering", "manager", "auditor", "admin")}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def client(self):
        from api.main import app
        self.addCleanup(app.dependency_overrides.clear)
        stack = [patch.dict(os.environ, {"GOVERNED_RAG_PROFILE": "operation08"}),
                 patch("enterprise.catalog.DATABASE", self.db), patch("enterprise.runtime.enabled", return_value=False)]
        for item in stack:
            item.start()
            self.addCleanup(item.stop)
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def ask(self, client, role, question):
        response = client.post("/query", json={"question": question},
                               headers={"Authorization": "Bearer " + self.tokens[role]})
        self.assertEqual(response.status_code, 200, response.text)
        return frames(response.text)[-1]

    def get(self, client, role, path):
        return client.get(path, headers={"Authorization": "Bearer " + self.tokens[role]})

    def test_01_loading_and_indexing(self):
        self.assertEqual({k: self.publication[k] for k in ("corpus", "documents", "catalog_records", "chunks")},
                         {"corpus": "ukgov-functional-standards-public-v1", "documents": 19,
                          "catalog_records": 192, "chunks": 902})
        with self.catalog.transaction() as db:
            state = db.execute("SELECT generation,corpus,snapshot_sha,dense_model FROM catalog_state").fetchone()
            self.assertEqual(tuple(state), (1, public_corpus.PUBLIC_CORPUS_ID, public_corpus.PUBLIC_CORPUS_SHA, None))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chunks WHERE dense_vector IS NOT NULL").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM versions WHERE provenance=?", (APPROVED_PROVENANCE,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT action FROM mutations").fetchall()[0][0], "publish-public-snapshot")

    def test_02_browse_provenance_and_role_visibility(self):
        client = self.client()
        system = self.get(client, "public", "/system").json()
        self.assertEqual((system["corpus"], system["provider_status"], system["hosted_research"]),
                         (public_corpus.PUBLIC_CORPUS_ID, "disabled", False))
        admin = self.get(client, "admin", "/catalog").json()["documents"]
        public = self.get(client, "public", "/catalog").json()["documents"]
        self.assertEqual((len(admin), len(public)), (192, 32))
        self.assertTrue(all("Open Government Licence v3.0" in row["provenance"] and "https://www.gov.uk/" in row["provenance"]
                            for row in admin))
        self.assertEqual({row["authority"] for row in public}, {"public"})
        record = next(row for row in admin if row["filename"] == "govs-005-digital-s03.txt")
        history = self.get(client, "admin", f"/catalog-history?document_id={record['document_id']}").json()
        self.assertEqual([(v["state"], v["effective"]) for v in history["versions"]], [("active", "2026-10-01")])
        self.assertEqual(self.get(client, "public", f"/catalog-history?document_id={record['document_id']}").status_code, 403)

    def test_03_grounded_answer_with_traceable_citation(self):
        client = self.client()
        result = self.ask(client, "public", "What are the functional standards?")
        self.assertEqual(result["decision"], "answer", result)
        chunk = result["retrieval_metadata"][0]["chunk_id"]
        citation = self.get(client, "public", f"/catalog-citation?chunk_id={chunk}").json()
        self.assertEqual(citation["filename"], "guide-functional-standards-s03.txt")
        self.assertIn("https://www.gov.uk/government/publications/guide-to-functional-standards/guide-to-functional-standards",
                      citation["provenance"])
        self.assertIn("Functional standards are set by each function to provide direction and advice", citation["body"])

    def test_04_simulated_role_dependent_availability(self):
        client = self.client()
        for role, decision in (("engineering", "answer"), ("public", "refuse")):
            result = self.ask(client, role, "What is digital transformation?")
            self.assertEqual(result["decision"], decision, (role, result))
        for role, decision in (("auditor", "answer"), ("manager", "refuse")):
            result = self.ask(client, role, "What are the risk registers?")
            self.assertEqual(result["decision"], decision, (role, result))
            if decision == "refuse":
                self.assertNotIn("risk register", json.dumps(result).lower().replace("what are the risk registers", ""))

    def test_05_missing_evidence_is_withheld(self):
        client = self.client()
        result = self.ask(client, "manager", "What is the cyber insurance excess?")
        self.assertEqual((result["decision"], result["reason_code"]), ("refuse", "insufficient_evidence"))

    def test_06_persistence_after_restart(self):
        copy = Path(self.tmp.name) / "restarted.sqlite"
        with sqlite3.connect(self.db) as source, sqlite3.connect(copy) as target:
            source.backup(target)
        restarted = Catalog(copy)
        actor = restarted.authenticate(hash_bytes(self.tokens["employee"].encode()))
        generation, rows = restarted.inventory_snapshot(actor)
        self.assertEqual((generation, len(rows)), (1, 32 + 22))

    def test_07_isolation(self):
        with self.assertRaisesRegex(Rejected, "snapshot-already-published-or-modified"):
            public_corpus.publish(self.catalog)
        from enterprise import corpus
        with self.assertRaisesRegex(Rejected, "snapshot-already-published-or-modified"):
            with patch("enterprise.corpus.vectors_for", side_effect=AssertionError("no embedding expected")), \
                    patch("enterprise.corpus.copy_cache_if_needed"):
                corpus.publish(self.catalog, embed=None)
        tampered = Path(self.tmp.name) / "tampered.json"
        shutil.copyfile(public_corpus.PUBLIC_CORPUS_PATH, tampered)
        tampered.write_bytes(tampered.read_bytes().replace(b"shall", b"may", 1))
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            public_corpus.load(tampered)
        from enterprise import catalog
        with patch.dict(os.environ, {"GOVERNED_RAG_CATALOG_RUNTIME": "relative/catalog"}):
            with self.assertRaises(RuntimeError):
                catalog._local_runtime()
        with patch.dict(os.environ, {"GOVERNED_RAG_CATALOG_RUNTIME": str(catalog.DEFAULT_RUNTIME)}):
            with self.assertRaises(RuntimeError):
                catalog._local_runtime()


if __name__ == "__main__":
    unittest.main()
