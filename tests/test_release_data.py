"""The release accepts two corpora, each only as its exact approved publication with a complete retrieval index."""
from contextlib import closing, nullcontext
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from api.main import app
from enterprise import corpus, public_corpus, retrieval, runtime
from enterprise.catalog import Catalog, Rejected, Source, hash_bytes, local_index
from secure_release import state

VERSIONS = "SELECT id,filename,title,checksum,authority,acl,provenance,effective,source_version,content FROM versions ORDER BY id"


def rows(file, query):
    with closing(sqlite3.connect(file)) as db:
        return db.execute(query).fetchall()


class ReleaseCorporaFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = Path(cls.enterClassContext(TemporaryDirectory()))
        catalog = Catalog(cls.shared / "public.sqlite")
        catalog.initialize()
        public_corpus.publish(catalog)
        catalog.rotate("op08-public-admin", "admin")
        # The frozen synthetic source with placeholder learned vectors: the real ones need hosted inference.
        synthetic = Catalog(cls.shared / "synthetic.sqlite")
        synthetic.initialize()
        with patch.object(corpus, "CACHE", cls.shared / "none"), patch.object(corpus, "OP07_CACHE", cls.shared / "none"), \
                patch.object(corpus, "vectors_for",
                             lambda chunks, *_: [[1.0] + [0.0] * (corpus.DIMENSIONS - 1)] * len(chunks)):
            corpus.publish(synthetic, None)
        with closing(sqlite3.connect(cls.shared / "ledger.sqlite")) as db, db:
            db.execute("CREATE TABLE calls(id INTEGER PRIMARY KEY, fixture TEXT)")
            db.execute("INSERT INTO calls VALUES(1,'synthetic watermark')")

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.root / "source.sqlite"
        self.use("public")
        self.live = self.root / "live"
        self.enterContext(patch.object(state, "lock_state", lambda root: nullcontext()))
        self.projection = self.enterContext(patch.object(state, "load_projection", return_value={"synthetic": True}))

    def use(self, name):
        with closing(sqlite3.connect(self.shared / f"{name}.sqlite")) as old, closing(sqlite3.connect(self.source)) as new:
            old.backup(new)
            new.execute("PRAGMA journal_mode=DELETE")

    def seed(self):
        return state.initialize_release(self.source, self.shared / "ledger.sqlite", self.root, self.live)

    def refused(self, message):
        with self.assertRaisesRegex(RuntimeError, message):
            self.seed()
        self.assertEqual([path.name for path in self.root.iterdir() if not path.name.startswith("source.sqlite")], [])

    def edit(self, statement, *values):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute(statement, values)


class ReleaseCorpora(ReleaseCorporaFixture):
    def test_release_constants_match_the_public_corpus_module_and_the_workload(self):
        self.assertEqual((state.PUBLIC_CORPUS, state.PUBLIC_SNAPSHOT),
                         (public_corpus.PUBLIC_CORPUS_ID, public_corpus.PUBLIC_CORPUS_SHA))
        script = Path(__file__).parents[1] / "infra" / "private-pilot" / "acceptance-workload.py"
        spec = importlib.util.spec_from_file_location("acceptance_workload", script)
        workload = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(workload)
        self.assertEqual({name: corpus for name, (corpus, _) in workload.CORPORA.items()},
                         {"synthetic": state.CORPUS, "public": state.PUBLIC_CORPUS})

    def test_public_snapshot_is_seeded_unchanged_with_every_identity_held(self):
        self.assertEqual(self.seed()["generation"], 1)
        self.assertEqual(rows(self.live / state.CATALOG, VERSIONS), rows(self.shared / "public.sqlite", VERSIONS))
        self.assertEqual(rows(self.live / state.CATALOG, "SELECT count(*) FROM versions"), [(192,)])
        self.assertEqual(rows(self.live / state.CATALOG, "SELECT subject,enabled FROM principals"),
                         [("op08-public-admin", 0)])
        state.require_operational(self.live)
        state.issue_role(self.live, "op08-pilot-public", "public", self.root / "public.token")
        state.backup_state(self.live, self.root / "backup")
        state.verified_backup(self.root / "backup")
        with self.assertRaisesRegex(RuntimeError, "backup or quarantined"):
            state.require_operational(self.root / "backup")
        # The live state keeps working after an operator change; only the seed source must be unmodified.
        self.edit_live_record()
        self.assertEqual(state.validate_state(self.live)["generation"], 2)

    def edit_live_record(self):
        catalog = Catalog(self.live / state.CATALOG)
        actor = catalog.authenticate(hash_bytes(catalog.rotate("op08-pilot-admin", "admin").encode()))
        version, document = rows(catalog.file, "SELECT id,doc_id FROM versions WHERE authority='management' LIMIT 1")[0]
        catalog.mutate(actor, "reclassify", uuid4().hex, doc=document, version=version, authority="public")

    def test_public_release_holds_and_shows_no_research_results(self):
        self.seed()
        self.projection.assert_not_called()
        self.assertIsNone(state.read_research(self.live))
        catalog = Catalog(self.live / state.CATALOG)
        headers = {"Authorization": "Bearer " + catalog.rotate("op08-pilot-auditor", "auditor")}
        stored = state.read_research
        with patch("enterprise.catalog.DATABASE", catalog.file), patch("api.research.RELEASE_MODE", True), \
                patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}), \
                patch.object(state, "read_research", lambda root: stored(self.live)), TestClient(app) as client:
            response = client.get("/research-summary", headers=headers)
        self.assertEqual((response.status_code, response.json()),
                         (503, {"detail": "Verified research results are unavailable."}))

    def test_synthetic_release_still_carries_its_research_projection(self):
        self.use("synthetic")
        self.assertEqual(self.seed()["generation"], 1)
        self.projection.assert_called_once()
        self.assertEqual(state.read_research(self.live), {"synthetic": True})

    def test_other_snapshots_and_corpora_are_refused(self):
        for column, value in (("snapshot_sha", "0" * 64), ("snapshot_sha", None), ("corpus", "another-corpus"),
                              ("generation", 0)):
            with self.subTest(column=column, value=value):
                self.use("public")
                self.edit(f"UPDATE catalog_state SET {column}=?", value)
                self.refused("approved release corpus")

    def test_public_catalog_changed_after_publication_is_refused(self):
        """A record reclassified by the earlier defect lost its attribution. No such catalog can enter a release."""
        catalog = Catalog(self.source)
        actor = catalog.authenticate(hash_bytes(catalog.rotate("op08-fixture-admin", "admin").encode()))
        version, document = rows(self.source, "SELECT id,doc_id FROM versions WHERE authority='management' LIMIT 1")[0]
        catalog.mutate(actor, "reclassify", uuid4().hex, doc=document, version=version, authority="public")
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("PRAGMA journal_mode=DELETE")
        self.refused("unmodified publication")

    # Each fault leaves SQLite structurally valid and the recorded corpus, digest and generation unchanged.
    RECORD = "(SELECT id FROM versions WHERE authority='management' ORDER BY id LIMIT 1)"
    OTHER = "(SELECT id FROM versions WHERE authority='public' ORDER BY id LIMIT 1)"

    def test_pinned_identities_derive_from_the_frozen_sources(self):
        for name, key in (("public", state.PUBLIC_CORPUS), ("synthetic", state.CORPUS)):
            with self.subTest(name):
                self.assertEqual(state.published_identity(self.shared / f"{name}.sqlite"), state.PUBLISHED[key])

    def test_seed_refuses_any_retrieval_index_fault(self):
        text = "Altered evidence."
        [(_, _, checksum, vector)] = local_index(text.encode())
        first = f"WHERE pos=0 AND version_id={self.RECORD}"
        faults = {
            "missing chunk": ("DELETE FROM chunks WHERE (version_id,pos) IN (SELECT id,chunk_count-1 FROM versions "
                              "WHERE chunk_count>1 ORDER BY id LIMIT 1)",),
            "additional chunk": (f"INSERT INTO chunks SELECT version_id,99,body,checksum,local_vector,NULL FROM chunks {first}",),
            "altered text, same count": (f"UPDATE chunks SET body=?,checksum=?,local_vector=? {first}", text, checksum, vector),
            "altered vector": (f"UPDATE chunks SET local_vector=? {first}", vector),
            "renumbered chunk": (f"UPDATE chunks SET pos=99 {first}",),
            "chunk of another record": (f"""UPDATE chunks SET (body,checksum,local_vector)=(SELECT body,checksum,local_vector
                                        FROM chunks WHERE pos=0 AND version_id={self.OTHER}) {first}""",),
        }
        for corpus_name in ("public", "synthetic"):
            for fault, statement in faults.items():
                with self.subTest(fault, corpus=corpus_name):
                    self.use(corpus_name)
                    self.edit(*statement)
                    self.refused("retrieval index")
        self.use("public")
        self.edit(f"UPDATE chunks SET dense_vector='[1.0]' {first}")
        self.refused("retrieval index")

    def replace_content(self):
        """Substitute one record's content and keep every value derived from it consistent."""
        raw = b"Substituted policy text."
        version = rows(self.source, f"SELECT {self.RECORD}")[0][0]
        [(_, text, checksum, vector)] = local_index(raw)
        self.edit("DELETE FROM chunks WHERE version_id=?", version)
        self.edit("INSERT INTO chunks VALUES(?,0,?,?,?,NULL)", version, text, checksum, vector)
        self.edit("UPDATE versions SET content=?,checksum=?,chunk_count=1 WHERE id=?", raw, hash_bytes(raw), version)

    def remove_record(self):
        version, document = rows(self.source, f"SELECT id,doc_id FROM versions WHERE id={self.RECORD}")[0]
        self.edit("DELETE FROM chunks WHERE version_id IN (SELECT id FROM versions WHERE doc_id=?)", document)
        self.edit("UPDATE documents SET current_version=NULL WHERE id=?", document)
        self.edit("DELETE FROM versions WHERE doc_id=?", document)
        self.edit("DELETE FROM documents WHERE id=?", document)

    def add_record(self, deleted=False):
        catalog = Catalog(self.source)
        actor = catalog.authenticate(hash_bytes(catalog.rotate("op08-fixture-admin", "admin").encode()))
        made = catalog.mutate(actor, "create", uuid4().hex, source=Source(
            "extra.txt", "Extra record", "public", "test", "2026-12-23", None, b"An additional record."))
        if deleted:
            catalog.mutate(actor, "delete", uuid4().hex, doc=made["document_id"], version=made["version_id"])
        else:
            self.edit("UPDATE catalog_state SET generation=1")

    def test_seed_refuses_any_record_fault(self):
        faults = {
            "content": self.replace_content, "missing record": self.remove_record, "additional record": self.add_record,
            "configuration": lambda: self.edit("UPDATE catalog_state SET dense_model='another-model'"),
            "deletion": lambda: self.edit(f"""UPDATE documents SET deleted=1
                                             WHERE id=(SELECT doc_id FROM versions WHERE id={self.RECORD})"""),
            "classification": lambda: self.edit(f"UPDATE versions SET authority='public' WHERE id={self.RECORD}"),
            "access list": lambda: self.edit(f"""UPDATE versions SET acl=(SELECT acl FROM versions WHERE id={self.OTHER})
                                              WHERE id={self.RECORD}"""),
        } | {column: lambda column=column: self.edit(f"UPDATE versions SET {column}=? WHERE id={self.RECORD}", value)
             for column, value in (("provenance", "operator-synthetic-local"), ("effective", "2020-01-01"),
                                   ("source_version", "GOV.UK revision 2020-01-01"), ("title", "Another title"),
                                   ("checksum", "0" * 64), ("owner", "someone-else"))}
        for corpus_name in ("public", "synthetic"):
            for fault, apply in faults.items():
                with self.subTest(fault, corpus=corpus_name):
                    self.use(corpus_name)
                    apply()
                    self.refused("exactly the approved publication")

    def test_digest_changed_with_the_content_and_active_objects_are_refused(self):
        self.replace_content()
        self.edit("UPDATE catalog_state SET snapshot_sha=?", "1" * 64)
        self.refused("approved release corpus")
        self.edit("UPDATE catalog_state SET corpus=?", state.CORPUS)
        self.refused("exactly the approved publication")
        self.use("public")
        self.edit("CREATE TRIGGER late AFTER UPDATE ON principals BEGIN UPDATE versions SET title='late'; END")
        self.refused("unexpected database objects")

    def test_the_copied_catalog_is_judged_not_the_source(self):
        """The source is changed or replaced between the first checks and the copy."""
        copy = state.snapshot
        for change, message in ((lambda: self.edit("DELETE FROM chunks WHERE pos=1"), "retrieval index"),
                                (lambda: state.reset_sessions(self.source), "not from release state")):
            def changed(source, target):
                if source == self.source:
                    change()
                copy(source, target)
            with self.subTest(message), patch.object(state, "snapshot", changed):
                self.use("public")
                self.refused(message)

    def test_a_deleted_operator_record_does_not_block_the_synthetic_seed(self):
        """The approved historical synthetic catalog holds one. A record that is still active is refused above."""
        self.use("synthetic")
        self.add_record(deleted=True)
        self.assertEqual(self.seed()["generation"], 3)
        state.require_operational(self.live)

    def test_a_state_seeded_without_verification_is_not_operational(self):
        """States seeded by rejected candidates carry the hold record only, so their content was never verified."""
        self.seed()
        state.require_operational(self.live)
        catalog = self.live / state.CATALOG
        for reason in (None, "0" * 64, "hold-principals"):
            with self.subTest(reason), closing(sqlite3.connect(catalog)) as db, db:
                db.execute("DELETE FROM mutations WHERE action='verify-publication'" if reason is None else
                           "INSERT INTO mutations(request_id,at,actor,role,action,result,reason) VALUES"
                           f"('x',0,'local-operator','operator','verify-publication','committed','{reason}')")
            for attempt in (lambda: state.require_operational(self.live),
                            lambda: state.issue_role(self.live, "op08-pilot-public", "public", self.root / "x.token"),
                            lambda: state.backup_state(self.live, self.root / "copy")):
                with self.assertRaisesRegex(RuntimeError, "seed record"):
                    attempt()
        self.assertFalse((self.root / "x.token").exists() or (self.root / "copy").exists())
        with self.assertRaisesRegex(RuntimeError, "not from release state"):
            state.initialize_release(catalog, self.shared / "ledger.sqlite", self.root, self.root / "again")


class OfflineRetrievalIsolation(ReleaseCorporaFixture):
    """Offline answers never read learned vectors, and damaged data they do need is refused in a controlled way."""

    QUESTION = "What is the visitor booking lead time?"

    def setUp(self):
        super().setUp()
        self.use("synthetic")
        self.reads = []
        connect = Catalog.connect

        def watched(catalog):
            db = connect(catalog)
            db.set_authorizer(lambda action, table, column, *_: (
                self.reads.append(table) if action == sqlite3.SQLITE_READ and column == "dense_vector" else None,
                sqlite3.SQLITE_OK)[1])
            return db

        self.enterContext(patch.object(Catalog, "connect", watched))
        self.enterContext(patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}))

    def ask(self, *paths):
        catalog = Catalog(self.live / state.CATALOG)
        token = catalog.rotate("op08-pilot-admin", "admin")
        with patch("enterprise.catalog.DATABASE", catalog.file), \
                TestClient(app, raise_server_exceptions=False, headers={"Authorization": "Bearer " + token}) as client:
            answer = client.post("/query", json={"question": self.QUESTION})
            return answer, *(client.get(path) for path in paths)

    def answer(self):
        response, = self.ask()
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]
        self.assertEqual(events[-1]["decision"], "answer")
        return events[0]["content"], events[-1]["reason_code"], events[-1]["retrieval_metadata"]

    def damage(self, statement, *values):
        with closing(sqlite3.connect(self.live / state.CATALOG)) as db, db:
            db.execute(statement, values)
            db.execute("DELETE FROM rate_windows")

    def test_learned_vectors_in_any_state_leave_offline_answers_unchanged(self):
        ones = [1.0] * corpus.DIMENSIONS
        stored = ("[1.0]", "[0.1,", "", "null", "7", "{}", json.dumps(ones + [1.0]), json.dumps(["x"] + ones[1:]),
                  json.dumps([float("nan")] + ones[1:]), json.dumps([float("inf")] + ones[1:]),
                  json.dumps([0.0] * corpus.DIMENSIONS), "[" + "9" * 400 + "]", "[" * 100_000, b"\xff\xfe", None)
        self.edit("UPDATE chunks SET dense_vector='[1.0]' WHERE rowid=(SELECT min(rowid) FROM chunks)")
        self.seed()  # Seeding leaves learned vectors unchecked, so the runtime must not depend on them.
        with patch.object(retrieval, "unit", side_effect=AssertionError("Offline retrieval parsed a learned vector.")):
            expected = self.answer()
            self.assertIn("visitor", expected[0].casefold())
            for value in stored:
                with self.subTest(str(value)[:12]):
                    self.damage("UPDATE chunks SET dense_vector=?", value)
                    self.assertEqual(self.answer(), expected)
            self.damage("UPDATE catalog_state SET dense_model='another-model',dense_dimension=NULL")
            self.assertEqual(self.answer(), expected)
        self.assertEqual(self.reads, [])

    def test_only_an_admitted_hosted_request_reads_learned_vectors(self):
        self.seed()
        catalog = Catalog(self.live / state.CATALOG)
        actor = catalog.authenticate(hash_bytes(catalog.rotate("op08-pilot-admin", "admin", research=False).encode()))
        self.assertEqual(retrieval.ActiveIndex(catalog, actor, learned=False).learned, {})
        with patch.object(retrieval, "RELEASE_MODE", True):  # Not even a caller that asks for them.
            self.assertEqual(retrieval.ActiveIndex(catalog, actor, learned=True).learned, {})
        self.assertEqual(self.reads, [])
        with patch("enterprise.runtime.Catalog", lambda: catalog), patch.object(runtime, "enabled", lambda: True), \
                patch.object(runtime, "pilot_case", lambda *_: "L1"):
            runtime.execute(self.QUESTION, actor, None, True)  # Approved, but this principal is not eligible.
        self.assertEqual(self.reads, [])
        # Positive control: the research-compatible view still reads, checks and normalizes every one of them.
        view = retrieval.ActiveIndex(catalog, actor)
        self.assertEqual(view.learned.keys(), view.chunks.keys())
        self.assertTrue(self.reads)
        for value in ("[1.0]", "not json", "null", "[" * 100_000):
            with self.subTest(value[:12]):
                self.damage("UPDATE chunks SET dense_vector=?", value)
                with self.assertRaisesRegex(Rejected, "learned-index-shape-mismatch"):
                    retrieval.ActiveIndex(catalog, actor)

    def test_damaged_values_that_retrieval_needs_are_refused_without_an_unhandled_error(self):
        self.seed()
        clean = (self.live / state.CATALOG).read_bytes()
        faults = [("chunks", "local_vector", value, "local-index-shape-mismatch") for value in (
            "not json", "null", "7", "{}", "[1.0]", json.dumps([float("nan")] * 256), "[" * 100_000, b"\xff",
            json.dumps([10 ** 400] + [0] * 255), "[1" + "0" * 5000 + "]")]
        faults += [("versions", "acl", value, "access-list-unreadable") for value in (
            "not json", "null", '"public"', "[1]", "[" * 100_000, b"\xff")]
        faults += [("versions", "content", "text", "document-integrity-failed"),
                   ("chunks", "body", b"\xff", "chunk-integrity-failed")]
        for table, column, value, reason in faults:
            with self.subTest(column, value=str(value)[:12]):
                (self.live / state.CATALOG).write_bytes(clean)
                self.damage(f"UPDATE {table} SET {column}=?", value)
                query, inventory = self.ask("/catalog")
                self.assertEqual((query.status_code, query.json()), (503, {"detail": reason}))
                self.assertEqual(inventory.status_code, 503 if column == "acl" else 200)


if __name__ == "__main__":
    unittest.main()


class CatalogFaultsWhileServing(ReleaseCorporaFixture):
    """A catalog that fails under a running service gives controlled refusals on every route, never an unhandled error."""

    READS = ("/session", "/system", "/catalog", "/catalog-audit", "/documents", "/vector-stats")

    def setUp(self):
        super().setUp()
        self.use("synthetic")
        self.seed()
        self.enterContext(patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}))
        self.file = self.live / state.CATALOG
        self.enterContext(patch("enterprise.catalog.DATABASE", self.file))
        token = Catalog(self.file).rotate("op08-pilot-admin", "admin")
        self.client = self.enterContext(TestClient(app, raise_server_exceptions=False,
                                                   headers={"Authorization": "Bearer " + token}))

    def codes(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        return {path: self.client.get(path).status_code for path in self.READS} | {
            "query": self.client.post("/query", json={"question": "What is the visitor booking lead time?"}).status_code,
            "mutation": self.client.post("/catalog", json={"operation": "create"}).status_code}

    def test_a_missing_catalog_is_refused_everywhere_and_not_recreated(self):
        self.assertEqual({self.codes()[path] for path in (*self.READS, "query")}, {200})
        absent = self.root / "absent.sqlite"
        with patch("enterprise.catalog.DATABASE", absent), patch("enterprise.catalog.RELEASE_MODE", True):
            self.assertEqual(set(self.codes().values()), {503})
            self.assertEqual(self.client.get("/session").json(), {"detail": "catalog-unavailable"})
        self.assertFalse(absent.exists())
        self.assertEqual(self.client.get("/session").status_code, 200)

    def test_a_catalog_that_cannot_be_opened_stops_the_start(self):
        """It must not leave a service that reports healthy and fails every request after the fault has passed."""
        with closing(sqlite3.connect(self.file, isolation_level=None)) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError), TestClient(app):
                self.fail("The service started without its catalog.")
            db.execute("ROLLBACK")
        with TestClient(app, headers=self.client.headers) as restarted:
            self.assertEqual(restarted.get("/system").status_code, 200)

    def test_a_missing_state_row_and_a_held_lock_are_refused(self):
        with closing(sqlite3.connect(self.file, isolation_level=None)) as db:
            db.execute("BEGIN IMMEDIATE")  # Another writer: a read whose authorization cannot be rechecked is withheld.
            self.assertEqual((self.client.post("/query", json={"question": "x"}).status_code,
                              self.client.post("/catalog", json={"operation": "create"}).status_code,
                              self.client.get("/catalog").status_code), (503, 503, 409))
            db.execute("ROLLBACK")
            db.execute("DELETE FROM catalog_state")
        for path in ("/system", "/catalog", "/documents"):
            with self.subTest(path):
                response = self.client.get(path)
                self.assertEqual((response.status_code, response.json()), (503, {"detail": "catalog-state-unavailable"}))
        response = self.client.post("/query", json={"question": "x"})
        self.assertEqual((response.status_code, response.json()), (503, {"detail": "catalog-state-unavailable"}))

    def test_system_and_research_views_state_only_what_is_available(self):
        """The synthetic catalog holds learned vectors, but no answer of this profile can use them."""
        system = self.client.get("/system").json()
        self.assertEqual((system["learned_index"], system["provider_status"], system["configured_inference"]),
                         (None, "disabled", "local-extractive"))
        with patch("api.research.RELEASE_MODE", True):  # No /state on this machine: the projection is missing.
            response = self.client.get("/research-summary")
        self.assertEqual((response.status_code, response.json()),
                         (503, {"detail": "Verified research results are unavailable."}))
