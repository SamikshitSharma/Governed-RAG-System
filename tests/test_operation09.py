"""Regression checks for the reviewed application profile boundaries."""
from pathlib import Path
import base64
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.auth import Principal, require_principal
from api.main import app
from api.research import integration_projection
from enterprise.catalog import Catalog, RUNTIME, hash_bytes
from experiments.corpus import DATA, SyntheticStore, build_index, corpus_chunks, read, validate_index
from modern_rag import runtime


class ReviewRegressions(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(dir=RUNTIME)
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_semantic_stats_match_storage_in_hosted_and_fallback_configuration(self):
        self.addCleanup(app.dependency_overrides.clear)
        app.dependency_overrides[require_principal] = lambda: Principal("demo-public", "public")
        manifest = {"corpus_version": "synthetic-test"}
        with patch("modern_rag.runtime.active", return_value=True), \
             patch("modern_rag.runtime.index") as semantic, \
             patch("modern_rag.runtime.SyntheticStore") as store:
            semantic.return_value.ready.return_value = True
            semantic.return_value.manifest = manifest
            semantic.return_value.chunks = {}
            store.return_value.authorized_inventory.return_value = (["synthetic.txt"], 4)
            client = TestClient(app)
            for approved, backend, count in [(False, "chromadb", 4), (True, "sqlite-hybrid", 0)]:
                with self.subTest(approved=approved), patch.object(runtime, "provider_enabled", return_value=approved):
                    system = client.get("/system").json()
                    stats = client.get("/vector-stats").json()
                    self.assertEqual(system["configured_vector_store"], "sqlite-hybrid")
                    self.assertEqual(system["vector_store"], backend)
                    self.assertEqual(stats["backend"], backend)
                    self.assertEqual(stats["total_chunks"], count)
                    self.assertEqual(system["local_fallback"], "signed-token-hash-v1")
                    self.assertIsNotNone(system["learned_index"])

    def test_denied_mutation_never_charges_administration_quota(self):
        database = self.directory / "catalog.sqlite"
        catalog = Catalog(database)
        catalog.initialize()
        roles = {role: catalog.rotate("op08-" + role, role) for role in ("public", "admin")}
        self.assertIsNotNone(catalog.authenticate(hash_bytes(roles["public"].encode())))
        client = TestClient(app)
        with patch("enterprise.catalog.DATABASE", database), \
             patch("enterprise.api.active", return_value=True), \
             patch("enterprise.catalog.active", return_value=True), \
             patch("enterprise.catalog.Catalog.rate", autospec=True) as rate:
            for role, expected in (("public", 403), ("admin", 422)):
                response = client.post("/catalog", json={"operation": "invalid"},
                                       headers={"Authorization": "Bearer " + roles[role]})
                self.assertEqual(response.status_code, expected)
                if role == "public":
                    rate.assert_not_called()
            self.assertEqual(rate.call_count, 1)
            self.assertEqual(rate.call_args.args[1].role, "admin")

    def test_demo_skips_other_profile_json_and_rejects_unexpected_rows(self):
        # Chroma holds mapped files until its process exits on Windows.
        env_path = str(Path(__file__).resolve().parents[1])
        command = "import runpy,sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_path(sys.argv.pop(1), run_name='__main__')"
        subprocess.run([sys.executable, "-c", command, env_path, __file__, str(self.directory)],
                       check=True, timeout=25)

    def test_demo_starts_on_an_index_built_in_a_separate_process(self):
        repo = Path(__file__).resolve().parents[1]
        index = self.directory / "fresh-index"
        environment = dict(os.environ, CHROMA_PATH=str(index), GOVERNED_RAG_PROFILE="synthetic-demo",
                           GOVERNED_RAG_LOG_DIR=str(self.directory / "logs"), EMBEDDING_BACKEND="local",
                           ANONYMIZED_TELEMETRY="False", PYTHON_DOTENV_DISABLED="1")
        for name in ("OP07_MODE", "OP07_APPROVED", "OP08_APPROVED", "GOVERNED_RAG_RELEASE",
                     "GOVERNED_RAG_COMPLETION_APPROVAL_SHA256", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
            environment.pop(name, None)
        build = ("import sys; from pathlib import Path; from experiments.corpus import DATA, build_index, read; "
                 "build_index(Path(sys.argv[1]), read(DATA / 'corpus-v1.json'))")
        subprocess.run([sys.executable, "-B", "-c", build, str(index)], check=True, cwd=repo,
                       env=environment, timeout=45)
        serve = ("import runpy,sys; suite=runpy.run_path(sys.argv[1]); "
                 "from pathlib import Path; suite['demo_startup_check'](Path(sys.argv[2]))")
        subprocess.run([sys.executable, "-B", "-c", serve, __file__, str(self.directory)], check=True,
                       cwd=repo, env=environment, timeout=45)

    def test_citations_and_metadata_history_follow_the_active_role_and_version(self):
        database = self.directory / "catalog.sqlite"
        catalog = Catalog(database)
        catalog.initialize()
        credentials = {role: catalog.rotate("op08-" + role, role) for role in ("admin", "auditor", "public")}

        def auth(role):
            return {"Authorization": "Bearer " + credentials[role]}

        client = TestClient(app)
        source = {"filename": "work-instruction.txt", "title": "Work instruction", "authority": "public",
                  "content_b64": base64.b64encode(b"Lead time: 3 days").decode()}
        with patch("enterprise.catalog.DATABASE", database), patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}):
            created = client.post("/catalog", json={"operation": "create", **source}, headers=auth("admin"))
            self.assertEqual(created.status_code, 200)
            before = created.json()
            document = before["document_id"]
            cite = "/catalog-citation?chunk_id=" + document + "_" + before["version_id"] + "_000"
            history = "/catalog-history?document_id=" + document
            self.assertEqual(client.get(cite, headers=auth("public")).json()["body"], "Lead time: 3 days")
            self.assertEqual(client.get(history, headers=auth("public")).status_code, 403)
            self.assertEqual(client.get(history[:-1] + ("0" if history[-1] != "0" else "1"),
                                        headers=auth("public")).status_code, 403)
            change = client.post("/catalog", json={"operation": "reclassify", "document_id": document,
                                                  "version_id": before["version_id"], "authority": "financial"},
                                 headers=auth("admin"))
            self.assertEqual(change.status_code, 200)
            self.assertEqual(client.get(cite, headers=auth("public")).status_code, 404)
            self.assertEqual(client.get(cite, headers=auth("admin")).status_code, 404)
            self.assertEqual(client.get(history, headers=auth("auditor")).status_code, 404)
            history_payload = client.get(history, headers=auth("admin"))
            self.assertEqual(history_payload.status_code, 200)
            self.assertEqual({entry["state"] for entry in history_payload.json()["versions"]}, {"active", "retired"})
            self.assertNotIn("Lead time", history_payload.text)

    def test_integration_projection_validates_digest_and_returns_only_aggregates(self):
        # The production artifacts stay outside Git. Small hermetic fixtures check the projection.
        from api import research
        materials = [
            {"cases": [{"expected": "answer", "decision": "refuse", "question": "private fixture"}]},
            {"after": {"exact": 8, "case_count": 8}},
            {"results": [{"expected": "refuse", "decision": "refuse"}]},
            {"benchmark": {"cases": 120, "partitions": {"development": 35, "candidate-held-out": 85},
                           "intent_families": 62, "executed": False, "independent_review": False}},
        ]
        import hashlib
        import json
        manifest = {}
        for index, material in enumerate(materials):
            source = self.directory / f"fixture-{index}.json"
            encoded = json.dumps(material).encode()
            source.write_bytes(encoded)
            manifest[source.name] = hashlib.sha256(encoded).hexdigest()
        with patch.object(research, "INTEGRATIONS", manifest):
            projection = integration_projection(self.directory)
            self.assertEqual([row["matches"] for row in projection["matrices"]], [0, 8, 1])
            self.assertFalse(projection["benchmark"]["executed"])
            self.assertNotIn("private fixture", json.dumps(projection))
            source.write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "digest"):
                integration_projection(self.directory)


def demo_check(directory):
    demo = directory / "demo"
    store, chunks, _ = build_index(demo, read(DATA / "corpus-v1.json"))
    legacy = directory / "vector_db"
    legacy.mkdir()
    (legacy / f"{store.collection_name}.json").write_text("invalid non-demo input", encoding="utf-8")
    with patch("vector_store.BASE_DIR", directory):
        reopened = SyntheticStore(demo)
    validate_index(reopened, chunks)
    reopened.collection.add(ids=["unexpected-test-id"], documents=["Synthetic test data"],
                            embeddings=[[0.1] * 256], metadatas=[{"test": "fixture"}])
    with unittest.TestCase().assertRaisesRegex(RuntimeError, "validated synthetic"):
        validate_index(reopened, chunks)


def demo_startup_check(directory):
    case = unittest.TestCase()
    registry = directory / "demo-identities.json"
    token = secrets.token_urlsafe(32)
    registry.write_text(json.dumps([{"subject": "demo-snapshot-manager", "role": "manager",
        "sha256": hashlib.sha256(token.encode("ascii")).hexdigest(), "expires_at": int(time.time()) + 90}]),
        encoding="utf-8")
    headers = {"Authorization": "Bearer " + token}
    with patch.dict(os.environ, {"GOVERNED_RAG_IDENTITY_FILE": str(registry)}):
        with TestClient(app) as client:
            system = client.get("/system", headers=headers)
            case.assertEqual(system.status_code, 200)
            case.assertEqual(system.json()["profile"], "synthetic-demo")
            case.assertEqual(system.json()["corpus"], "alder-circuit-corpus-v1.0.0")
            case.assertEqual(client.get("/system").status_code, 401)
        chunks = corpus_chunks(read(DATA / "corpus-v1.json"))
        store = SyntheticStore()
        target = chunks[0].chunk_id
        original = store.collection.get(ids=[target], include=["metadatas"])["metadatas"][0]
        case.assertEqual(original["created_at"], "2026-11-30T00:00:00+00:00")
        case.assertEqual(original["updated_at"], original["created_at"])
        for key, changed in (("created_at", "2026-11-29T00:00:00+00:00"),
                             ("effective_from", "2026-11-29"), ("allowed_roles", '["admin"]')):
            store.collection.update(ids=[target], metadatas=[{**original, key: changed}])
            with case.assertRaisesRegex(RuntimeError, "validated synthetic"):
                validate_index(store, chunks)
        with case.assertRaisesRegex(RuntimeError, "validated synthetic"), TestClient(app):
            case.fail("A tampered synthetic index reached API readiness")


if __name__ == "__main__":
    demo_check(Path(sys.argv[1]))
