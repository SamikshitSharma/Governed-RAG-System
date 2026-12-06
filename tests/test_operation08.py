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

    def test_active_catalog_capacity_failure_does_not_publish(self):
        with patch("enterprise.catalog.MAX_ACTIVE_CHUNKS",1):
            with self.assertRaisesRegex(Rejected,"active-catalog-capacity"):
                self.mutate("create",source=SOURCE)
        self.assertEqual(self.catalog.inventory(self.admin),[])
        with self.catalog.transaction() as db:
            self.assertEqual(db.execute("SELECT generation FROM catalog_state").fetchone()[0],0)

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

    def test_release_is_serialized_against_a_real_concurrent_delete(self):
        target = self.mutate("create", source=SOURCE)
        snapshot = ActiveIndex(self.catalog, self.public)
        guard = self.catalog.release_lock(self.public, snapshot.generation)
        invoked = threading.Event()
        def delete():
            invoked.set()
            return self.mutate("delete", target)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(delete)
                self.assertTrue(invoked.wait(1))
                try:
                    self.assertFalse(pending.done())
                finally:
                    guard.close()
                self.assertEqual(pending.result(timeout=3)["state"], "deleted")
        finally:
            guard.close()
        with self.assertRaisesRegex(Rejected, "query-snapshot-invalidated"):
            self.catalog.release_lock(self.public, snapshot.generation)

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


class CorpusAndHostingTests(unittest.TestCase):
    def setUp(self):
        RUNTIME.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=RUNTIME)
        self.addCleanup(tmp.cleanup)
        self.runtime = Path(tmp.name)
        self.file = self.runtime / "catalog.sqlite"
        self.catalog = Catalog(self.file)
        self.catalog.initialize()
        self.admin = self.make("admin", research=True)
        self.public = self.make("public")

    def make(self, role, research=False):
        token = self.catalog.rotate(f"op08-{role}", role, research=research)
        return self.catalog.authenticate(hash_bytes(token.encode()))

    def synthetic_index(self):
        from enterprise import corpus
        offline = lambda texts, phase: [[1.0] + [0.0]*1535 for _ in texts]
        with patch.object(corpus, "CACHE", self.runtime / "cache.sqlite"), patch.object(corpus,"OP07_CACHE",self.runtime/"never.sqlite"):
            return corpus.publish(self.catalog, offline)

    def test_corpus_benchmark_partition_and_active_dual_index(self):
        from enterprise.corpus import benchmark_summary
        report = self.synthetic_index()
        self.assertEqual(report["documents"], 76)
        self.assertTrue(250 <= report["chunks"] <= 500)
        self.assertEqual(benchmark_summary()["cases"],120)
        view = ActiveIndex(self.catalog,self.admin)
        self.assertEqual(view.local.keys(),view.learned.keys())
        self.assertEqual(len(view.local),report["chunks"])
        self.assertEqual({len(v) for v in view.learned.values()},{1536})
        self.assertTrue(all(x.metadata.authority == "public" for x in ActiveIndex(self.catalog,self.public).chunks.values()))
        with self.catalog.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM versions").fetchone()[0],84)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
        with self.assertRaisesRegex(Rejected, "snapshot-already-published"):
            self.synthetic_index()

    def test_reclassify_drops_old_dense_evidence_and_local_boundary(self):
        self.synthetic_index()
        view = ActiveIndex(self.catalog,self.public)
        selected = next(row for row in self.catalog.inventory(self.admin) if row["filename"]=="visitor-access.txt")
        before = {key for key,chunk in view.chunks.items() if chunk.metadata.doc_id==selected["document_id"]}
        self.assertTrue(before and before <= view.learned.keys())
        result = self.catalog.mutate(self.admin,"reclassify","change",
                                     doc=selected["document_id"],version=selected["version_id"],authority="financial")
        self.assertNotEqual(result["version_id"],selected["version_id"])
        self.assertFalse(before & ActiveIndex(self.catalog,self.public).chunks.keys())
        after = ActiveIndex(self.catalog,self.admin)
        self.assertFalse(before & after.learned.keys())
        self.assertTrue(any(chunk.metadata.doc_id==result["document_id"] and key not in after.learned
                            for key,chunk in after.chunks.items()))

    def test_hosted_question_requires_exact_role_fixture_grant_and_confirmation(self):
        from enterprise import runtime
        from enterprise.corpus import INTEGRATION_PATH
        from models import DecisionType
        import json
        self.synthetic_index()
        q = json.loads(INTEGRATION_PATH.read_bytes())["cases"][0]["query"]
        engineer = self.make("engineering", research=True)
        response = type("Response", (), {"pipeline_stages":{"release": {}}})()
        with patch("enterprise.catalog.DATABASE",self.file), patch("enterprise.runtime.enabled",return_value=True),              patch("enterprise.runtime.ResearchProvider",return_value=object()) as provider,              patch("enterprise.runtime.run",return_value=response) as run:
            out, _ = runtime.execute(q,self.public,synthetic_confirmed=True)
            self.assertNotEqual(out.final_decision,DecisionType.ANSWER)
            runtime.execute(q,self.admin,synthetic_confirmed=False)
            runtime.execute(q,self.admin,synthetic_confirmed=True)
            runtime.execute(q,engineer,synthetic_confirmed=False)
            runtime.execute(q+" extra",engineer,synthetic_confirmed=True)
            provider.assert_not_called()
            runtime.execute(q,engineer,synthetic_confirmed=True)
            provider.assert_called_once()
            self.assertEqual(run.call_args.args[0],q)
            self.assertEqual(run.call_args.args[2],"engineering")

    def test_missing_dense_record_selects_independent_local_fallback(self):
        from enterprise.runtime import execute
        self.synthetic_index()
        self.catalog.mutate(self.admin,"create","local-only",source=replace(SOURCE,filename="temporary-fallback-fixture.txt"))
        with patch("enterprise.catalog.DATABASE",self.file), patch("enterprise.runtime.enabled",return_value=True),              patch("enterprise.runtime.ResearchProvider") as provider:
            with patch("enterprise.runtime.pilot_case",return_value="L1"):
                ans,_ = execute("What is the handover period?",self.admin,synthetic_confirmed=True)
        provider.assert_not_called()
        self.assertEqual(ans.pipeline_stages["release"]["fallback_reason"],"active-view-includes-local-only-evidence")
        self.assertEqual(ans.pipeline_stages["release"]["verification_backend"],"local-exact")
        self.assertIn("3 days",ans.response_text)

    def test_operation_08_budget_scope_preserves_07_attempts(self):
        from modern_rag.providers import EMBED, MODELS, Ledger, Unavailable
        p=self.runtime/"provider-ledger.sqlite"
        old=Ledger(p,{"openai":(1,500000000)})
        op8=Ledger(p,{"openai":(1,250000000)},operation="op08")
        model=MODELS[EMBED]
        old.reserve(model,"fixture","development",100,0)
        called=op8.reserve(model,"fixture","development",100,0)
        op8.complete(called,model,10,0,"complete")
        for l in (old,op8):
            with self.assertRaises(Unavailable):
                l.reserve(model,"fixture","development",100,0)
        with Catalog(p).transaction() as db:
            self.assertEqual([tuple(x) for x in db.execute("SELECT operation,charged FROM calls ORDER BY id")],
                             [("op07",2000),("op08",200)])
