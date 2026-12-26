from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.main import app
from enterprise.catalog import Catalog, Rejected


class SessionReleaseTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(TemporaryDirectory())
        database = Path(directory) / "catalog.sqlite"
        database.touch()
        self.catalog = Catalog(database)
        self.catalog.initialize()
        self.subject = "op08-release-review"
        self.token = self.catalog.rotate(self.subject, "auditor", ttl=600)
        self.headers = {"Authorization": "Bearer " + self.token}
        stack.enter_context(patch("enterprise.catalog.DATABASE", database))
        stack.enter_context(patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}))
        self.client = stack.enter_context(TestClient(app))

    def test_metadata_responses_obey_the_final_release_decision(self):
        # The aggregate fixture keeps the test independent of workstation evidence files.
        with patch("api.research.research_projection", return_value={"documents": 0}), \
             patch("api.research.integration_projection", return_value={}), \
             patch("secure_release.state.read_research", return_value={"documents": 0}):
            for path in ("/session", "/system", "/documents", "/vector-stats", "/catalog",
                         "/catalog-audit", "/research-summary"):
                with self.subTest(path=path):
                    self.assertEqual(self.client.get(path, headers=self.headers).status_code, 200)
                    with patch.object(Catalog, "release_lock", side_effect=Rejected(409, "fixture")):
                        response = self.client.get(path, headers=self.headers)
                    self.assertEqual(response.status_code, 409)
                    self.assertEqual(response.json(), {"detail": "catalog-view-changed"})
                    self.assertEqual(response.headers["cache-control"], "no-store")

    def test_expiry_boundary_and_persisted_revocation_across_requests(self):
        with self.catalog.transaction() as db:
            expiry = db.execute("SELECT expires FROM sessions WHERE subject=?", (self.subject,)).fetchone()[0]
        with patch("enterprise.catalog.time.time", return_value=expiry - 0.01):
            self.assertEqual(self.client.get("/catalog-audit", headers=self.headers).status_code, 200)
        with patch("enterprise.catalog.time.time", return_value=expiry):
            self.assertEqual(self.client.get("/catalog-audit", headers=self.headers).status_code, 401)

        self.assertEqual(self.client.post("/session-revoke", headers=self.headers).status_code, 200)
        for path in ("/session", "/catalog-audit", "/research-summary"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path, headers=self.headers).status_code, 401)
