from __future__ import annotations

import base64
import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from enterprise.catalog import Catalog, MAX_BYTES, RUNTIME, Rejected, Source, hash_bytes, prepare_text
from enterprise.retrieval import ActiveIndex, LocalView


SOURCE = Source("handover.txt", "Service handover", "public", "service", "2024-01-01", None,
                b"Handover period: 3 days\n\nHandover window: Friday")
REPLACEMENT = replace(SOURCE, raw=b"Handover period: 4 days")


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        RUNTIME.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=RUNTIME)
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "test.sqlite"
        self.catalog = Catalog(self.db)
        self.catalog.initialize()
        self.tokens = {role: self.catalog.rotate(f"op08-{role}", role)
                       for role in ("admin", "public", "auditor", "engineering")}
        self.admin = self.actor("admin")
        self.public = self.actor("public")

    def actor(self, role):
        return self.catalog.authenticate(hash_bytes(self.tokens[role].encode()))

    def mutate(self, action, target=None, source=None, authority=None):
        target = target or {}
        return self.catalog.mutate(self.admin, action, action + "-request",
                                   doc=target.get("document_id"), version=target.get("version_id"),
                                   source=source, authority=authority)

    def test_duplicate_filename_and_client_chosen_identifiers(self):
        mint = self.mutate("create", source=SOURCE)
        with self.assertRaisesRegex(Rejected, "filename-or-identifier-conflict"):
            self.mutate("create", source=replace(SOURCE, filename="HANDOVER.txt"))
        with self.assertRaisesRegex(Rejected, "server-assigned-identity-required"):
            self.mutate("create", mint, source=SOURCE)
        self.assertEqual(self.catalog.inventory(self.admin)[0]["version_id"], mint["version_id"])

    def test_shorter_replacement_removes_old_tail_from_both_views(self):
        created = self.mutate("create", source=SOURCE)
        old = ActiveIndex(self.catalog, self.public)
        replacement = self.mutate("replace", created, source=REPLACEMENT)
        current = ActiveIndex(self.catalog, self.public)
        self.assertEqual(replacement["document_id"], created["document_id"])
        self.assertNotEqual(replacement["version_id"], created["version_id"])
        self.assertEqual(len(old.local), 2)
        self.assertEqual(len(current.local), 1)
        self.assertFalse(old.chunks.keys() & current.chunks.keys())
        self.assertNotIn("Friday", "".join(c.text for c in current.chunks.values()))
        with self.assertRaisesRegex(Rejected, "query-snapshot-invalidated"):
            self.catalog.release_lock(self.public, old.generation)

    def test_reclassification_invalidates_read_and_deletion_is_explicit(self):
        created = self.mutate("create", source=SOURCE)
        snapshot = ActiveIndex(self.catalog, self.public)
        restricted = self.mutate("reclassify", created, authority="financial")
        self.assertEqual(ActiveIndex(self.catalog, self.public).chunks, {})
        self.assertEqual(len(ActiveIndex(self.catalog, self.admin).chunks), 2)
        with self.assertRaisesRegex(Rejected, "version-precondition-failed"):
            self.mutate("delete", created)
        with self.assertRaisesRegex(Rejected, "query-snapshot-invalidated"):
            self.catalog.release_lock(self.public, snapshot.generation)
        self.assertEqual(self.mutate("delete", restricted)["state"], "deleted")
        with self.assertRaisesRegex(Rejected, "document-not-found"):
            self.mutate("delete", restricted)
        with self.assertRaisesRegex(Rejected, "document-not-found"):
            self.mutate("delete", {"document_id": "1"*32, "version_id": "2"*32})

    def test_concurrent_replacement_only_one_commit(self):
        target = self.mutate("create", source=SOURCE)
        barrier = threading.Barrier(2)
        def replace_once(_):
            barrier.wait()
            try:
                self.mutate("replace", target, source=REPLACEMENT)
                return "committed"
            except Rejected as exc:
                return exc.reason
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(replace_once, range(2)))
        self.assertCountEqual(results, ["committed", "version-precondition-failed"])

    def test_success_requires_audit_and_crash_uncommitted_work_disappears(self):
        created = self.mutate("create", source=SOURCE)
        with self.catalog.transaction(write=True) as db:
            db.execute("""CREATE TRIGGER fail_publication BEFORE INSERT ON mutations
                       WHEN NEW.action='replace' AND NEW.result='committed'
                       BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        with self.assertRaisesRegex(Rejected, "publication-rolled-back"):
            self.mutate("replace", created, source=REPLACEMENT)
        pending = self.catalog.connect()
        pending.execute("BEGIN IMMEDIATE")
        pending.execute("UPDATE documents SET deleted=1")
        pending.close()  # No commit or cleanup dependency.
        reopened = Catalog(self.db)
        self.assertEqual(reopened.inventory(self.admin)[0]["version_id"], created["version_id"])
        self.assertEqual(len(ActiveIndex(reopened, self.public).local), 2)
        self.assertEqual(reopened.review_mutations(self.actor("auditor"))[0]["reason"], "publication-rolled-back")

    def test_catalog_role_and_session_revocation(self):
        with self.assertRaisesRegex(Rejected, "operation-not-permitted"):
            self.catalog.mutate(self.public, "create", "blocked", source=SOURCE)
        with self.assertRaisesRegex(Rejected, "operation-not-permitted"):
            self.catalog.review_mutations(self.public)
        selected = ActiveIndex(self.catalog, self.public)
        self.catalog.rotate("op08-public", "engineering", ttl=60)
        self.assertIsNone(self.actor("public"))
        with self.assertRaisesRegex(Rejected, "query-snapshot-invalidated"):
            self.catalog.release_lock(self.public, selected.generation)
        self.catalog.revoke("op08-admin")
        with self.assertRaisesRegex(Rejected, "session-inactive"):
            self.mutate("create", source=SOURCE)

    def test_ttl_and_rate_limit_fail_closed(self):
        with self.assertRaises(ValueError):
            self.catalog.rotate("op08-public", "public", 86400)
        with self.catalog.transaction(write=True) as db:
            db.execute("UPDATE sessions SET expires=0 WHERE subject='op08-public'")
        self.assertIsNone(self.actor("public"))
        self.catalog.rate(self.admin, "fixture", 1, 10)
        with self.assertRaisesRegex(Rejected, "request-rate-limit"):
            self.catalog.rate(self.admin, "fixture", 1, 10)

    def test_parser_bounds_and_invalid_paths(self):
        for raw in (b"%PDF-1.7 body", b"PK\x03\x04 compressed", b"\xffparser", b"x"*(MAX_BYTES+1),
                    b"a"*1501, b"plain\n\n"*21):
            with self.subTest(raw_size=len(raw)), self.assertRaises(Rejected):
                prepare_text(raw)
        for name in ("../bad.txt", "CON.txt", "file.pdf"):
            with self.subTest(name=name), self.assertRaises(Rejected):
                self.mutate("create", source=replace(SOURCE, filename=name))

    def test_actual_routes_and_mutation_during_answer(self):
        from api.main import app
        from enterprise import runtime
        env = {"GOVERNED_RAG_PROFILE": "operation08"}
        payload = {"operation":"create", "filename":"handover.txt", "title":"Service handover",
                   "authority":"public", "content_b64":base64.b64encode(SOURCE.raw).decode()}
        headers = lambda role: {"Authorization":"Bearer " + self.tokens[role]}
        self.addCleanup(app.dependency_overrides.clear)
        with patch.dict(os.environ,env), patch("enterprise.catalog.DATABASE",self.db), TestClient(app) as client:
            self.assertEqual(client.get("/session", headers=headers("public")).json()["role"],"public")
            self.assertEqual(client.post("/catalog", json=payload, headers=headers("public")).status_code,403)
            self.assertEqual(client.post("/catalog", json=payload|{"user_role":"admin"},
                                         headers=headers("admin")).status_code,422)
            minted = client.post("/catalog", json=payload, headers=headers("admin"))
            self.assertEqual(minted.status_code,200,minted.text)
            result = client.post("/query", json={"question":"What is the handover period?"}, headers=headers("public"))
            self.assertIn('"decision": "answer"',result.text)
            self.assertIn("3 days",result.text)
            self.assertEqual(client.get("/catalog-audit",headers=headers("auditor")).status_code,200)
            original = runtime.execute
            def then_reclassify(*args):
                result = original(*args)
                self.mutate("reclassify", minted.json(), authority="financial")
                return result
            with patch("enterprise.runtime.execute", side_effect=then_reclassify):
                stale = client.post("/query",json={"question":"What is the handover period?"},headers=headers("public"))
            self.assertIn("query-snapshot-invalidated",stale.text)
            self.assertNotIn("3 days",stale.text)
            self.assertNotIn("handover.txt",stale.text)
            self.assertEqual(client.post("/session-revoke",headers=headers("public")).status_code,200)
            self.assertEqual(client.get("/session",headers=headers("public")).status_code,401)
