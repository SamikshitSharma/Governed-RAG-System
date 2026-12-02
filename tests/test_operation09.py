"""Regression checks for the reviewed application profile boundaries."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.auth import Principal, require_principal
from api.main import app
from enterprise.catalog import Catalog, RUNTIME, hash_bytes
from experiments.corpus import DATA, SyntheticStore, build_index, read, validate_index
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


if __name__ == "__main__":
    demo_check(Path(sys.argv[1]))
