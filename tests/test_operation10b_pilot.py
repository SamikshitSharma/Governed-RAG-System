"""Private-pilot regression coverage for reclassifying versioned circulars."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.main import app
from enterprise.catalog import APPROVED_PROVENANCE, Catalog, Source, get_roles_for_authority
from modern_rag.index import PREPROCESSING
from modern_rag.providers import DIMENSIONS, EMBED


class ReclassificationPrecedenceTests(TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        directory = self.stack.enter_context(TemporaryDirectory())
        path = Path(directory) / "catalog.sqlite"
        path.touch()
        self.catalog = Catalog(path)
        self.catalog.initialize()
        self.tokens = {role: self.catalog.rotate(f"op08-pilot-{role}", role) for role in ("admin", "public")}
        self.older = self.publish("handover-v1", "3 days", "C1")
        self.newer = self.publish("handover-v2", "5 days", "C2", "C1")
        self.stack.enter_context(patch("enterprise.catalog.DATABASE", path))
        self.stack.enter_context(patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}))
        self.client = self.stack.enter_context(TestClient(app))

    def publish(self, name, value, version, supersedes=None):
        source = Source(f"{name}.txt", "Service handover circular", "public", "service",
                        "2025-01-01", None, f"Handover period: {value}".encode(),
                        provenance=APPROVED_PROVENANCE, series="handover-circular",
                        source_version=version, supersedes_source_version=supersedes)
        document = f"{version[-1]:0>32}"
        dense = [[1.0] + [0.0] * (DIMENSIONS - 1)]
        with self.catalog.transaction(write=True) as db:
            db.execute("INSERT INTO documents VALUES(?,?,NULL,0,'fixture',1,'fixture',1)",
                       (document, source.filename))
            version_id = self.catalog.insert_version(db, document, source, "fixture", dense=dense)
            db.execute("UPDATE documents SET current_version=? WHERE id=?", (version_id, document))
            db.execute("UPDATE catalog_state SET dense_model=?,dense_dimension=?,preprocessing=?",
                       (EMBED, DIMENSIONS, PREPROCESSING))
        return {"document_id": document, "version_id": version_id}

    def headers(self, role):
        return {"Authorization": f"Bearer {self.tokens[role]}"}

    def reclassify(self, target, authority="employee", role="admin"):
        return self.client.post("/catalog", headers=self.headers(role),
                                json={"operation": "reclassify", "authority": authority, **target})

    def query(self, role):
        response = self.client.post("/query", headers=self.headers(role),
                                    json={"question": "What is the handover period?"})
        self.assertEqual(response.status_code, 200)
        self.assertIn('"decision": "answer"', response.text)
        return response.text

    def test_reclassification_preserves_precedence_and_rebuilds_the_authorized_view(self):
        response = self.reclassify(self.newer)
        self.assertEqual(response.status_code, 200, response.text)
        changed = response.json()
        self.assertEqual(changed["document_id"], self.newer["document_id"])
        self.assertNotEqual(changed["version_id"], self.newer["version_id"])

        with self.catalog.transaction() as db:
            version = db.execute("SELECT * FROM versions WHERE id=?", (changed["version_id"],)).fetchone()
            self.assertEqual(tuple(version[key] for key in ("scope", "series", "source_version",
                             "supersedes_source_version", "effective", "expires", "predecessor")),
                             ("service", "handover-circular", "C2", "C1", "2025-01-01", None,
                              self.newer["version_id"]))
            self.assertEqual(version["authority"], "employee")
            self.assertEqual(json.loads(version["acl"]), get_roles_for_authority("employee"))
            self.assertEqual(version["provenance"], "operator-synthetic-local")
            self.assertIsNone(db.execute("SELECT dense_vector FROM chunks WHERE version_id=?",
                                         (changed["version_id"],)).fetchone()[0])
        newer_ref = f'{changed["document_id"]}_{changed["version_id"]}_000'
        older_ref = f'{self.older["document_id"]}_{self.older["version_id"]}_000'
        prior_ref = f'{self.newer["document_id"]}_{self.newer["version_id"]}_000'
        admin_result, public_result = self.query("admin"), self.query("public")
        self.assertIn("5 days", admin_result)
        self.assertIn(newer_ref, admin_result)
        self.assertNotIn("3 days", admin_result)
        self.assertNotIn(older_ref, admin_result)
        self.assertIn("3 days", public_result)
        self.assertIn(older_ref, public_result)
        self.assertNotIn("5 days", public_result)
        self.assertNotIn(newer_ref, public_result)
        self.assertNotIn(prior_ref, admin_result)
        self.assertEqual(self.client.get("/catalog-citation", headers=self.headers("admin"),
                                        params={"chunk_id": newer_ref}).status_code, 200)
        self.assertEqual(self.client.get("/catalog-citation", headers=self.headers("public"),
                                        params={"chunk_id": newer_ref}).status_code, 404)
        self.assertEqual(self.client.get("/catalog-citation", headers=self.headers("admin"),
                                        params={"chunk_id": prior_ref}).status_code, 404)

    def test_reclassification_checks_version_and_attributes_committed_audit(self):
        self.assertEqual(self.reclassify(self.newer, role="public").status_code, 403)
        response = self.reclassify(self.newer)
        self.assertEqual(response.status_code, 200)
        stale = self.reclassify(self.newer, authority="financial")
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["detail"], "version-precondition-failed")
        with self.catalog.transaction() as db:
            row = db.execute("""SELECT actor,role,action,document_id,version_id,previous_authority,
                                      resulting_authority,result FROM mutations WHERE request_id=?""",
                             (response.headers["x-request-id"],)).fetchone()
            self.assertEqual(tuple(row), ("op08-pilot-admin", "admin", "reclassify",
                             self.newer["document_id"], response.json()["version_id"],
                             "public", "employee", "committed"))
            self.assertEqual(db.execute("SELECT generation FROM catalog_state").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone()[0], 3)

    def test_failed_reclassification_audit_rolls_back_state_and_chunks(self):
        with self.catalog.transaction(write=True) as db:
            db.execute("""CREATE TRIGGER withhold_reclassification_audit BEFORE INSERT ON mutations
                          WHEN NEW.action='reclassify' AND NEW.result='committed'
                          BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END""")
        response = self.reclassify(self.newer)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "publication-rolled-back")
        with self.catalog.transaction() as db:
            self.assertEqual(db.execute("SELECT current_version FROM documents WHERE id=?",
                                        (self.newer["document_id"],)).fetchone()[0], self.newer["version_id"])
            self.assertEqual(db.execute("SELECT generation FROM catalog_state").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM chunks WHERE dense_vector IS NOT NULL").fetchone()[0], 2)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            row = db.execute("SELECT actor,result,reason FROM mutations WHERE request_id=?",
                             (response.headers["x-request-id"],)).fetchone()
            self.assertEqual(tuple(row), ("op08-pilot-admin", "rejected", "publication-rolled-back"))


class PilotPrincipalContractTests(TestCase):
    """PR review 4800889336: the guest issues only op08-pilot principals with fixed roles."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "catalog.sqlite"
        path.touch()
        self.catalog = Catalog(path)
        self.catalog.initialize()

    def test_bootstrap_subjects_authenticate_with_their_issued_role_only(self):
        import hashlib

        for role in ("public", "manager", "admin"):  # Mirrors infra/private-pilot/bootstrap-guest.sh.
            with self.subTest(role=role):
                token = self.catalog.rotate(f"op08-pilot-{role}", role)
                actor = self.catalog.authenticate(hashlib.sha256(token.encode("ascii")).hexdigest())
                self.assertEqual((actor.subject, actor.role, actor.research), (f"op08-pilot-{role}", role, False))
        self.assertIsNone(self.catalog.authenticate(hashlib.sha256(b"unissued").hexdigest()))

    def test_malformed_subjects_unknown_roles_and_ineligible_research_fail_closed(self):
        for subject in ("pilot-admin", "OP08-pilot-admin", "op08-pilot/admin", "op08-pilot admin",
                        "op08-" + "a" * 33, "op08-"):
            with self.subTest(subject=subject), self.assertRaises(ValueError):
                self.catalog.rotate(subject, "admin")
        with self.assertRaises(ValueError):
            self.catalog.rotate("op08-pilot-root", "root")
        with self.assertRaises(ValueError):
            self.catalog.rotate("op08-pilot-public", "public", research=True)
        with self.catalog.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM principals").fetchone()[0], 0)
