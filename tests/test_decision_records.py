"""No part of a decision on a question leaves the server before its record is committed to the operational catalog."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

import audit_logger
from api import main
from api.main import app
from enterprise import catalog as catalog_module, runtime
from enterprise.catalog import Catalog, Source, hash_bytes
from secure_release import state
from test_release_data import ReleaseCorporaFixture, rows

QUESTION = "What is the visitor booking lead time?"
ANSWER = "2 business days"
COLUMNS = ["seq", "query_id", "event", "at", "actor", "role", "policy_version", "configuration_version", "generation",
           "decision", "reason_code", "evidence"]
INVALIDATED = ("invalidated", "refuse", "query-snapshot-invalidated", "[]")


class Wrapped:
    """A connection whose commit reports a failure, before or after the commit really happened."""

    def __init__(self, db, commits):
        self.db, self.commits = db, commits

    def __getattr__(self, name):
        return getattr(self.db, name)

    def commit(self):
        if self.commits:
            self.db.commit()
        raise sqlite3.OperationalError("disk I/O error")


class DecisionRecordFixture(ReleaseCorporaFixture):
    corpus = "synthetic"

    def setUp(self):
        super().setUp()
        self.use(self.corpus)
        self.seed()
        self.file = self.live / state.CATALOG
        self.catalog = Catalog(self.file)
        self.catalog.initialize()
        self.enterContext(patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}))
        self.enterContext(patch("enterprise.catalog.DATABASE", self.file))
        self.enterContext(patch.object(Catalog, "rate"))
        self.tokens = {role: self.catalog.rotate(f"op08-pilot-{role}", role)
                       for role in ("public", "manager", "executive", "auditor", "admin")}
        self.client = self.enterContext(TestClient(app, raise_server_exceptions=False))
        self.fault = None
        connect = Catalog.connect
        self.enterContext(patch.object(Catalog, "connect", lambda catalog: (
            self.fault(connect(catalog)) if self.fault else connect(catalog))))

    def headers(self, role):
        return {"Authorization": "Bearer " + self.tokens[role]}

    def ask(self, role="public", question=QUESTION):
        return self.client.post("/query", json={"question": question}, headers=self.headers(role))

    def actor(self, role):
        return self.catalog.authenticate(hash_bytes(self.tokens[role].encode()))

    def records(self, columns="event,decision,reason_code,evidence"):
        return rows(self.file, f"SELECT {columns} FROM decisions ORDER BY seq")

    def decided(self, action):
        """Run action after the decision is made and before it is recorded."""
        execute = runtime.execute

        def then(*args):
            result = execute(*args)
            action()
            return result
        return patch("enterprise.runtime.execute", then)

    def recorded(self, action):
        """Run action after the record is committed and before the response is handed over."""
        record = Catalog.record_decision

        def then(catalog, *args, event="decided"):
            record(catalog, *args, event=event)
            if event == "decided":
                action()
        return patch.object(Catalog, "record_decision", then)

    def execute(self, statement, *values):
        with closing(sqlite3.connect(self.file)) as db, db:
            return db.execute(statement, values).rowcount

    def withheld(self, response, status=503):
        self.assertEqual(response.status_code, status, response.text)
        for secret in (ANSWER, "chunk", "visitor", "governance", "answer"):
            self.assertNotIn(secret, response.text.casefold())
        if status == 503:
            self.assertEqual(response.json(), {"detail": "decision-release-unavailable"})
            self.assertEqual(response.headers["cache-control"], "no-store")

    def raw(self, send, role="public"):
        """Call the application as its server does, without a client that buffers or hides what was sent."""
        body = json.dumps({"question": QUESTION}).encode()
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
                 "path": "/query", "raw_path": b"/query", "query_string": b"", "root_path": "", "client": ("127.0.0.1", 1),
                 "server": ("127.0.0.1", 8000), "headers": [
                     (b"content-type", b"application/json"), (b"authorization", b"Bearer " + self.tokens[role].encode())]}
        sent = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():
            if sent:
                return sent.pop()
            await asyncio.sleep(3600)

        async def call():
            await app(scope, receive, send)
        asyncio.run(call())

    INTERVAL = "What is the fixture review interval?"

    def change(self, operation, role="admin", **fields):
        response = self.client.post("/catalog", json={"operation": operation, **fields}, headers=self.headers(role))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def fixture(self, authority, days=41, **target):
        """Create or replace the test document through the supported workflow."""
        body = f"# Fixture Review Interval\n\nThe fixture review interval is {days} days."
        return self.change("replace" if target else "create", filename="interval.txt", title="Fixture interval",
                           authority=authority, content_b64=base64.b64encode(body.encode()).decode(), **target)


class DecisionRecords(DecisionRecordFixture):
    def test_the_record_is_committed_before_the_first_byte_of_the_response(self):
        seen = []

        async def send(message):
            # Another connection sees only committed rows.
            seen.append((message["type"], message.get("body", b""), self.records()))
        self.raw(send)
        self.assertEqual(seen[0][0], "http.response.start")
        self.assertTrue(any(ANSWER.encode() in body for _, body, _ in seen))
        for kind, _, records in seen:
            with self.subTest(kind):
                self.assertEqual([row[:3] for row in records], [("decided", "answer", "grounded_answer")])

    def test_every_decision_is_recorded_as_it_was_released(self):
        cases = (("public", QUESTION, "answer"), ("public", "What is the current cash reconciliation threshold?", "refuse"),
                 ("manager", "What is the current loading control threshold?", "flag"))
        for role, question, decision in cases:
            with self.subTest(decision):
                response = self.ask(role, question)
                end = json.loads([line for line in response.text.splitlines() if line.startswith("data:")][-1][5:])
                row = dict(zip(COLUMNS, self.records("*")[-1]))
                self.assertEqual((end["decision"], end["reason_code"], end["query_id"]),
                                 (decision, row["reason_code"], row["query_id"]))
                self.assertEqual((row["event"], row["actor"], row["role"], row["generation"], row["decision"]),
                                 ("decided", f"op08-pilot-{role}", role, 1, decision))
                self.assertEqual((row["policy_version"], row["configuration_version"]),
                                 ("authority-roles-v1", "op08-operational-v1"))
                self.assertEqual(json.loads(row["evidence"]), [source["chunk_id"] for source in end["retrieval_metadata"]]
                                 if decision == "answer" else [])
        self.assertEqual(len(self.records()), len(cases))

    def test_a_record_holds_only_the_justified_fields(self):
        self.assertEqual([row[1] for row in rows(self.file, "PRAGMA table_info(decisions)")], COLUMNS)
        response = self.ask()
        stored = json.dumps(self.records("*"))
        source = json.loads(response.text.splitlines()[2][5:])["retrieval_metadata"][0]
        for private in (QUESTION, ANSWER, "visitor", source["document_name"], self.tokens["public"],
                        hash_bytes(self.tokens["public"].encode())):
            self.assertNotIn(private.casefold(), stored.casefold())
        self.assertIn(source["chunk_id"], stored)

    def test_a_response_is_withheld_when_its_record_cannot_be_saved(self):
        def raises(error):
            def fault(db):
                db.close()
                raise error
            return fault

        def read_only(db):
            db.execute("PRAGMA query_only=ON")
            return db

        connections = {
            "storage unavailable": raises(sqlite3.OperationalError("unable to open database file")),
            "corrupted": raises(sqlite3.DatabaseError("database disk image is malformed")),
            "read-only": read_only,
            "commit fails": lambda db: Wrapped(db, False),
        }
        questions = (("public", QUESTION), ("public", "What is the current cash reconciliation threshold?"),
                     ("manager", "What is the current loading control threshold?"))
        for name, fault in connections.items():
            for role, question in questions:
                with self.subTest(name, question=question), self.decided(lambda: setattr(self, "fault", fault)):
                    response = self.ask(role, question)
                    self.fault = None
                    self.withheld(response)
        self.assertEqual(self.records(), [])
        for name, statement in {
                "insert refused": "CREATE TRIGGER refuse BEFORE INSERT ON decisions BEGIN SELECT RAISE(ABORT,'refused'); END",
                "table missing": "DROP TABLE decisions"}.items():
            with self.subTest(name):
                self.execute(statement)
                self.withheld(self.ask())
        self.execute("DROP TRIGGER IF EXISTS refuse")
        self.catalog.initialize()
        self.assertIn(ANSWER, self.ask().text)

    def test_an_unexpected_writer_error_releases_nothing(self):
        for error in (RuntimeError("writer"), OSError(28, "No space left on device"), ValueError("writer")):
            with self.subTest(type(error).__name__), patch.object(Catalog, "record_decision", side_effect=error):
                self.withheld(self.ask(), 500)

    def test_a_commit_that_reports_failure_after_it_happened_still_withholds(self):
        with self.decided(lambda: setattr(self, "fault", lambda db: Wrapped(db, True))):
            response = self.ask()
        self.fault = None
        self.withheld(response)
        # The record says that the answer was approved. It never says that it was delivered.
        self.assertEqual([row[:2] for row in self.records()], [("decided", "answer")])

    def test_a_full_store_withholds_and_recovers(self):
        pages = rows(self.file, "PRAGMA page_count")[0][0]

        def full(db):
            db.execute(f"PRAGMA max_page_count={pages}")
            return db
        self.fault = full
        record = {"policy_version": "p", "configuration_version": "c", "decision": "refuse", "reason_code": "r"}
        actor, saved = self.actor("public"), 0
        with self.assertRaisesRegex(sqlite3.OperationalError, "full"):
            for saved in range(1000):
                self.catalog.record_decision(actor, 1, record | {"query_id": str(uuid4()), "evidence": ["x" * 300]})
        self.withheld(self.ask())
        self.assertEqual(len(self.records()), saved)
        self.fault = None
        self.assertIn(ANSWER, self.ask().text)

    def test_another_writer_delays_or_withholds_but_never_bypasses(self):
        with closing(sqlite3.connect(self.file, isolation_level=None, check_same_thread=False)) as other:
            with self.decided(lambda: other.execute("BEGIN IMMEDIATE")):
                self.withheld(self.ask())
            other.execute("ROLLBACK")
            self.assertEqual(self.records(), [])
            with self.recorded(lambda: other.execute("BEGIN IMMEDIATE")):  # Taken before the final check instead.
                self.withheld(self.ask())
            other.execute("ROLLBACK")
        self.assertEqual([row[:2] for row in self.records()], [("decided", "answer")])
        self.assertIn(ANSWER, self.ask().text)

    def changes(self):
        def mutate():
            self.catalog.mutate(self.actor("admin"), "create", uuid4().hex, source=Source(
                f"{uuid4().hex}.txt", "Another record", "public", "operator-synthetic", "2026-12-23", None, b"Another record."))
        subject = "op08-pilot-public"
        return {
            "sign-out": lambda: self.catalog.revoke(subject, digest=hash_bytes(self.tokens["public"].encode()), request_id="x"),
            "operator revocation": lambda: self.catalog.revoke(subject),
            "expiry": lambda: self.execute("UPDATE sessions SET expires=issued WHERE subject=?", subject),
            "role changed": lambda: self.execute("UPDATE principals SET role='contractor' WHERE subject=?", subject),
            "catalog changed": mutate,
        }

    def test_a_change_before_or_during_the_record_withholds_the_answer(self):
        for moment, before in ((self.decided, []), (self.recorded, ["decided"])):
            for name, change in self.changes().items():
                with self.subTest(name, moment=moment.__name__):
                    self.execute("DELETE FROM decisions")
                    self.execute("UPDATE principals SET enabled=1,role='public' WHERE subject='op08-pilot-public'")
                    self.tokens["public"] = self.catalog.rotate("op08-pilot-public", "public")
                    with moment(change):
                        response = self.ask()
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("query-snapshot-invalidated", response.text)
                    self.assertEqual(response.text.count("data: "), 1)
                    self.assertNotIn(ANSWER, response.text)
                    self.assertNotIn("chunk_id", response.text)
                    records = self.records()
                    self.assertEqual([row[0] for row in records], before + ["invalidated"])
                    self.assertEqual(records[-1], INVALIDATED)

    def test_a_withdrawal_that_cannot_be_recorded_sends_no_decision(self):
        def change():
            self.catalog.revoke("op08-pilot-public")
            self.execute("CREATE TRIGGER refuse BEFORE INSERT ON decisions BEGIN SELECT RAISE(ABORT,'refused'); END")
        with self.recorded(change):
            self.withheld(self.ask())

    def test_an_interrupted_transmission_is_never_recorded_as_delivered(self):
        async def broken(message):
            if message["type"] == "http.response.body":
                raise OSError("connection lost")

        async def stalled(message):
            if message["type"] == "http.response.body":
                await asyncio.sleep(3)
        for name, send in (("lost", broken), ("stalled", stalled)):
            with self.subTest(name):
                self.execute("DELETE FROM decisions")
                try:
                    self.raw(send)
                except (OSError, TimeoutError, RuntimeError, ExceptionGroup):
                    pass
                self.assertEqual([row[:2] for row in self.records()], [("decided", "answer")])
                self.execute("UPDATE catalog_state SET id=1")  # The handoff left no lock behind.
        self.assertFalse({"delivered", "sent", "released"} & set(COLUMNS))

    def test_simultaneous_answers_each_have_their_own_record(self):
        with ThreadPoolExecutor(8) as pool:
            responses = list(pool.map(lambda _: self.ask(), range(24)))
        answered = [json.loads(response.text.splitlines()[2][5:])["query_id"] for response in responses
                    if response.status_code == 200]
        self.assertEqual([response.status_code for response in responses], [200] * 24)
        self.assertEqual(sorted(answered), sorted(row[0] for row in self.records("query_id")))
        self.assertEqual(len(set(answered)), 24)

    def test_a_query_id_is_recorded_once(self):
        record = {"query_id": "one", "policy_version": "p", "configuration_version": "c", "decision": "answer",
                  "reason_code": "r", "evidence": []}
        self.catalog.record_decision(self.actor("public"), 1, record)
        with self.assertRaises(sqlite3.IntegrityError):
            self.catalog.record_decision(self.actor("public"), 1, record)
        with self.assertRaises(sqlite3.IntegrityError):  # A withdrawal can never carry an answer.
            self.catalog.record_decision(self.actor("public"), 1, record, event="invalidated")

    def test_only_audit_roles_read_records_and_only_evidence_they_may_open(self):
        self.catalog.mutate(self.actor("admin"), "create", uuid4().hex, source=Source(
            "zebra.txt", "Zebra crossing allowance", "executive", "operator-synthetic", "2026-12-23", None,
            b"# Zebra Crossing Allowance\n\nThe zebra crossing allowance is 41 days."))
        self.assertIn("41 days", self.ask("executive", "What is the zebra crossing allowance?").text)
        self.ask()
        self.assertEqual(self.client.get("/decision-audit").status_code, 401)
        views = {role: self.client.get("/decision-audit", headers=self.headers(role)) for role in self.tokens}
        self.assertEqual({role: view.status_code for role, view in views.items()},
                         {"public": 403, "manager": 403, "executive": 403, "auditor": 200, "admin": 200})
        self.assertEqual(views["executive"].json(), {"detail": "operation-not-permitted"})
        seen = {role: [(len(entry["evidence"]) > 0, entry["restricted_evidence"] > 0) for entry in
                       views[role].json()["decisions"]] for role in ("auditor", "admin")}
        self.assertEqual(seen, {"auditor": [(True, False), (False, True)], "admin": [(True, False), (True, False)]})
        for damaged in ("damaged", "7", "null", "[7]", "{}"):
            with self.subTest(damaged):
                self.execute("UPDATE decisions SET evidence=?", damaged)
                response = self.client.get("/decision-audit", headers=self.headers("admin"))
                self.assertEqual((response.status_code, response.json()), (503, {"detail": "decision-record-unreadable"}))
        self.execute("""UPDATE decisions SET evidence='["unknown"]'""")
        unknown = self.client.get("/decision-audit", headers=self.headers("admin")).json()["decisions"][0]
        self.assertEqual((unknown["evidence"], unknown["restricted_evidence"]), ([], 1))

    def cited(self, role):
        """Ask about the test document and return the evidence ID that its decision record holds."""
        self.assertIn(" days", self.ask(role, self.INTERVAL).text)
        return json.loads(self.records("evidence")[-1][0])[0]

    def assertNamed(self, chunk, *roles):
        """Only these roles see the ID. For the other audit role the same item is counted and appears nowhere."""
        stored = self.records("*")
        for role in ("auditor", "admin"):
            response = self.client.get("/decision-audit", headers=self.headers(role))
            entry = next(item for item in response.json()["decisions"] if item["query_id"] == stored[-1][1])
            self.assertEqual((entry["evidence"], entry["restricted_evidence"]), ([chunk], 0) if role in roles else ([], 1), role)
            if role not in roles:
                self.assertNotIn(chunk.split("_")[1], response.text)
        self.assertEqual(self.records("*"), stored)

    def opens(self, role, chunk):
        """What the citation and history routes give this role for the same evidence ID: (excerpt, listed version)."""
        document, version, _ = chunk.split("_")
        citation = self.client.get("/catalog-citation?chunk_id=" + chunk, headers=self.headers(role))
        history = self.client.get("/catalog-history?document_id=" + document, headers=self.headers(role))
        return citation.status_code == 200, version in history.text

    def test_evidence_is_named_only_while_the_reviewer_may_open_its_document_and_version(self):
        made = self.fixture("public")
        document, first = made["document_id"], made["version_id"]
        chunk = self.cited("public")
        self.assertTrue(chunk.startswith(f"{document}_{first}_"))
        self.assertNamed(chunk, "auditor", "admin")
        self.assertEqual([self.opens(role, chunk) for role in ("auditor", "admin")], [(True, True)] * 2)

        second = self.fixture("public", 42, document_id=document, version_id=first)["version_id"]
        self.assertNamed(chunk, "auditor", "admin")  # Retired, but still listed in the history.
        self.assertEqual([self.opens(role, chunk) for role in ("auditor", "admin")], [(False, True)] * 2)

        third = self.change("reclassify", document_id=document, version_id=second, authority="financial")["version_id"]
        self.assertNamed(chunk, "admin")
        self.assertEqual([self.opens(role, chunk) for role in ("auditor", "admin")], [(False, False), (False, True)])

        fourth = self.change("reclassify", document_id=document, version_id=third, authority="public")["version_id"]
        self.assertNamed(chunk, "auditor", "admin")

        self.change("delete", document_id=document, version_id=fourth)
        self.assertNamed(chunk)
        self.assertEqual([self.opens(role, chunk) for role in ("auditor", "admin")], [(False, False)] * 2)
        self.fixture("public")  # A new document with the same name does not bring the old one back.
        self.assertNamed(chunk)

    def test_evidence_from_a_version_once_restricted_stays_counted_after_the_document_opens(self):
        made = self.fixture("financial")
        chunk = self.cited("executive")
        self.assertNamed(chunk, "admin")
        self.change("reclassify", document_id=made["document_id"], version_id=made["version_id"], authority="public")
        self.assertNamed(chunk, "admin")
        self.assertEqual(self.opens("auditor", chunk), (False, False))

    def test_a_reference_that_does_not_resolve_exactly_is_only_counted(self):
        self.ask()
        chunk = json.loads(self.records("evidence")[0][0])[0]
        document, version, _ = chunk.split("_")
        other = rows(self.file, f"SELECT id FROM documents WHERE id<>'{document}' AND deleted=0 LIMIT 1")[0][0]
        for reference in ("", "_", document, f"{document}_{version}", f"{document}_{version}_999", f"{document}_{version}_0",
                          f"{other}_{version}_000", f"{document}_{'0' * 32}_000", "private " + chunk, chunk + "\n", chunk.upper()):
            with self.subTest(reference):
                self.execute("UPDATE decisions SET evidence=?", json.dumps([chunk, reference]))
                for role in ("auditor", "admin"):
                    entry = self.client.get("/decision-audit", headers=self.headers(role)).json()["decisions"][0]
                    self.assertEqual((entry["evidence"], entry["restricted_evidence"]), ([chunk], 1))

    def test_a_deletion_while_records_are_being_read_withholds_the_view(self):
        made = self.fixture("public")
        chunk = self.cited("public")
        review = Catalog.review_decisions

        def then(catalog, actor):
            result = review(catalog, actor)
            self.catalog.mutate(self.actor("admin"), "delete", uuid4().hex, doc=made["document_id"], version=made["version_id"])
            return result
        with patch.object(Catalog, "review_decisions", then):
            response = self.client.get("/decision-audit", headers=self.headers("auditor"))
        self.assertEqual((response.status_code, response.json()), (409, {"detail": "catalog-view-changed"}))
        self.assertNamed(chunk)

    def test_the_catalog_names_a_previous_version_only_to_roles_that_may_open_it(self):
        def predecessors(document):
            views = {role: self.client.get("/catalog", headers=self.headers(role)).json()["documents"] for role in self.tokens}
            return {role: [row["predecessor"] for row in view if row["document_id"] == document] for role, view in views.items()}
        made = self.fixture("financial")
        document, first = made["document_id"], made["version_id"]
        second = self.change("reclassify", document_id=document, version_id=first, authority="public")["version_id"]
        self.assertEqual(predecessors(document), {"public": [None], "manager": [None], "auditor": [None],
                                                  "executive": [first], "admin": [first]})
        self.fixture("public", 42, document_id=document, version_id=second)
        self.assertEqual(predecessors(document), {role: [second] for role in self.tokens})

    def test_only_the_oldest_records_beyond_the_bound_are_removed_and_the_count_is_shown(self):
        mutations = rows(self.file, "SELECT * FROM mutations")
        with patch.object(catalog_module, "MAX_DECISIONS", 3):
            asked = [json.loads(self.ask().text.splitlines()[2][5:])["query_id"] for _ in range(5)]
            view = self.client.get("/decision-audit", headers=self.headers("admin")).json()
        self.assertEqual([entry["query_id"] for entry in view["decisions"]], asked[:1:-1])
        self.assertEqual((view["limit"], view["removed"]), (3, 2))
        self.assertEqual(rows(self.file, "SELECT * FROM mutations"), mutations)

    def test_records_survive_restart_backup_and_inspection_but_not_a_new_seed(self):
        self.ask()
        kept = self.records("*")
        with TestClient(app) as restarted:
            self.assertEqual(restarted.get("/decision-audit", headers=self.headers("admin")).json()["decisions"][0]["query_id"],
                             kept[0][1])
        state.backup_state(self.live, self.root / "backup")
        state.verified_backup(self.root / "backup")
        state.recover_state(self.root / "backup", self.root / "inspection")
        for name in ("backup", "inspection"):
            self.assertEqual(rows(self.root / name / state.CATALOG, "SELECT * FROM decisions"), kept)
        # A workstation catalog that has answered questions is an approved source, but its records are not the release's.
        source = Catalog(self.source)
        source.initialize()
        actor = source.authenticate(hash_bytes(source.rotate("op08-workstation", "admin").encode()))
        source.record_decision(actor, 1, {"query_id": "w", "policy_version": "p", "configuration_version": "c",
                                          "decision": "refuse", "reason_code": "r", "evidence": []})
        state.initialize_release(self.source, self.shared / "ledger.sqlite", self.root, self.root / "new")
        self.assertEqual(rows(self.root / "new" / state.CATALOG, "SELECT * FROM decisions"), [])
        self.assertEqual(rows(self.source, "SELECT query_id FROM decisions"), [("w",)])

    def test_a_state_seeded_before_decision_records_gains_the_table_at_start(self):
        self.execute("DROP TABLE decisions")
        with TestClient(app):
            self.assertIn(ANSWER, self.ask().text)
        self.assertEqual(len(self.records()), 1)

    def test_acknowledged_records_survive_a_killed_process(self):
        with closing(self.catalog.connect()) as db:
            self.assertEqual((db.execute("PRAGMA synchronous").fetchone()[0], db.execute("PRAGMA journal_mode").fetchone()[0]),
                             (2, "wal"))
        script = ("import sys;from pathlib import Path;from enterprise.catalog import Catalog\n"
                  "c=Catalog(Path(sys.argv[1]));a=c.authenticate(sys.argv[2])\n"
                  "for n in range(100000):\n"
                  " c.record_decision(a,1,dict(query_id=str(n),policy_version='p',configuration_version='c',decision='answer',"
                  "reason_code='r',evidence=[]))\n"
                  " print(n,flush=True)\n")
        with subprocess.Popen([sys.executable, "-B", "-c", script, str(self.file), hash_bytes(self.tokens["public"].encode())],
                              stdout=subprocess.PIPE, text=True, cwd=Path(__file__).parents[1], env=dict(os.environ)) as writer:
            acknowledged = [writer.stdout.readline().strip() for _ in range(25)]
            writer.kill()
            acknowledged += writer.stdout.read().split()
        self.assertEqual(acknowledged[24], "24")
        state.integrity(self.file)
        self.assertLessEqual(set(acknowledged), {row[0] for row in self.records("query_id")})


class AdministrativeRecords(DecisionRecordFixture):
    """The administrative change log gives document details only while the reviewer may open that document and version."""

    DETAILS = ("document_id", "version_id", "previous_authority", "resulting_authority")
    HIDDEN = (None, None, None, None, True)

    def stored(self):
        with closing(sqlite3.connect(self.file)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute("SELECT * FROM mutations ORDER BY seq DESC LIMIT 100")]

    def details(self, role, count=None):
        """The document details of the newest events as one role gets them. Everything else must match the stored log."""
        stored = self.stored()
        response = self.client.get("/catalog-audit", headers=self.headers(role))
        self.assertEqual(response.status_code, 200)
        events = response.json()["events"]
        self.assertEqual(len(events), len(stored))
        for event, record in zip(events, stored):
            self.assertEqual({key: event[key] for key in event if key not in (*self.DETAILS, "restricted_details")},
                             {key: record[key] for key in record if key not in self.DETAILS})
            for key in self.DETAILS:
                self.assertIn(event[key], (None, record[key]))
            self.assertEqual(event["restricted_details"], any(event[key] != record[key] for key in self.DETAILS))
        self.assertEqual(self.stored(), stored)
        return [tuple(event[key] for key in (*self.DETAILS, "restricted_details")) for event in events[:count]][::-1], response.text

    def test_details_follow_the_document_through_replacement_reclassification_and_deletion(self):
        made = self.fixture("public")
        d, v1 = made["document_id"], made["version_id"]
        rows = [(d, v1, None, "public", False)]
        v2 = self.fixture("public", 42, document_id=d, version_id=v1)["version_id"]
        rows.append((d, v2, "public", "public", False))
        for role in ("auditor", "admin"):
            self.assertEqual(self.details(role, 2)[0], rows)

        v3 = self.change("reclassify", document_id=d, version_id=v2, authority="financial")["version_id"]
        rows.append((d, v3, "public", "financial", False))
        self.assertEqual(self.details("admin", 3)[0], rows)
        seen, text = self.details("auditor", 3)
        self.assertEqual(seen, [self.HIDDEN] * 3)
        for hidden in (d, v1, v2, v3, "financial"):
            self.assertNotIn(hidden, text)

        v4 = self.change("reclassify", document_id=d, version_id=v3, authority="public")["version_id"]
        rows.append((d, v4, "financial", "public", False))
        self.assertEqual(self.details("admin", 4)[0], rows)
        seen, text = self.details("auditor", 4)
        self.assertEqual(seen, [*rows[:2], (d, None, "public", None, True), (d, v4, None, "public", True)])
        for hidden in (v3, "financial"):
            self.assertNotIn(hidden, text)

        self.change("delete", document_id=d, version_id=v4)
        self.fixture("public")  # A new document with the same name does not bring the old one back.
        for role in ("auditor", "admin"):
            seen, text = self.details(role, 6)
            self.assertEqual(seen[:5], [self.HIDDEN] * 5)
            for hidden in (d, v1, v2, v3, v4, "financial"):
                self.assertNotIn(hidden, text)

    def test_an_active_restricted_document_is_identified_only_to_the_role_that_may_open_it(self):
        made = self.fixture("executive")
        seen, text = self.details("auditor", 1)
        self.assertEqual(seen, [self.HIDDEN])
        for hidden in (made["document_id"], made["version_id"]):
            self.assertNotIn(hidden, text)
        self.assertEqual(self.details("admin", 1)[0], [(made["document_id"], made["version_id"], None, "executive", False)])

    def test_references_that_do_not_resolve_are_withheld_from_both_roles(self):
        made = self.fixture("public")
        d, v1 = made["document_id"], made["version_id"]
        v2 = self.fixture("public", 42, document_id=d, version_id=v1)["version_id"]
        foreign = rows(self.file, f"SELECT id,current_version FROM documents WHERE id<>'{d}' AND deleted=0 LIMIT 1")[0][1]
        for document, version, status in (("0" * 32, "1" * 32, 404), (d, "1" * 32, 409), (d, foreign, 409), (d, v1, 409)):
            response = self.client.post("/catalog", json={"operation": "delete", "document_id": document, "version_id": version},
                                        headers=self.headers("admin"))
            self.assertEqual(response.status_code, status)
        for role in ("auditor", "admin"):
            seen, text = self.details(role, 4)
            self.assertEqual(seen, [self.HIDDEN, (d, None, None, None, True), (d, None, None, None, True), (d, v1, None, None, False)])
            for hidden in ("0" * 32, "1" * 32):
                self.assertNotIn(hidden, text)
        newest = rows(self.file, "SELECT max(seq) FROM mutations")[0][0]
        for values, expected in (((d, v2, "legal", "public"), (d, v2, None, "public", True)),
                                 ((d, v2, "public", "legal"), (d, v2, "public", None, True)),
                                 ((None, v2, "public", "public"), self.HIDDEN),
                                 ((d.upper(), v2, None, None), self.HIDDEN),
                                 ((d, None, "public", None), (d, None, None, None, True))):
            with self.subTest(values):
                self.execute("UPDATE mutations SET document_id=?,version_id=?,previous_authority=?,resulting_authority=? WHERE seq=?",
                             *values, newest)
                for role in ("auditor", "admin"):
                    self.assertEqual(self.details(role, 1)[0], [expected])

    def test_events_without_a_document_are_unchanged_and_other_roles_get_nothing(self):
        self.assertEqual(self.client.post("/catalog", json={}, headers=self.headers("manager")).status_code, 403)
        for role in ("auditor", "admin"):
            response = self.client.get("/catalog-audit", headers=self.headers(role))
            event = response.json()["events"][0]
            self.assertEqual([event[key] for key in ("action", "actor", "role", "result", "reason", "restricted_details")],
                             ["mutation-denied", "op08-pilot-manager", "manager", "rejected", "operation-not-permitted", False])
            self.assertFalse(any(event["restricted_details"] for event in response.json()["events"]))
        for role in ("public", "manager", "executive"):
            response = self.client.get("/catalog-audit", headers=self.headers(role))
            self.assertEqual((response.status_code, response.json()), (403, {"detail": "operation-not-permitted"}))
        self.assertEqual(self.client.get("/catalog-audit").status_code, 401)

    def test_a_change_while_the_log_is_being_read_withholds_the_view(self):
        review = Catalog.review_mutations
        for change in ({"action": "reclassify", "authority": "financial"}, {"action": "delete"}):
            made = self.fixture("public")

            def then(catalog, actor):
                result = review(catalog, actor)
                self.catalog.mutate(self.actor("admin"), change["action"], uuid4().hex, doc=made["document_id"],
                                    version=made["version_id"], authority=change.get("authority"))
                return result
            with self.subTest(change), patch.object(Catalog, "review_mutations", then):
                response = self.client.get("/catalog-audit", headers=self.headers("auditor"))
                self.assertEqual((response.status_code, response.json()), (409, {"detail": "catalog-view-changed"}))
            if change["action"] == "reclassify":
                current = rows(self.file, f"SELECT current_version FROM documents WHERE id='{made['document_id']}'")[0][0]
                self.change("delete", document_id=made["document_id"], version_id=current)
            self.assertNotIn(made["document_id"], self.details("auditor")[1])


class PublicCorpusDecisionRecords(DecisionRecordFixture):
    corpus = "public"

    def test_the_public_profile_records_and_withholds_in_the_same_way(self):
        question = "What are functional standards?"
        answer = self.ask(question=question)
        self.assertIn('"decision": "answer"', answer.text)
        self.assertEqual([row[:3] for row in self.records()], [("decided", "answer", "grounded_answer")])
        self.execute("CREATE TRIGGER refuse BEFORE INSERT ON decisions BEGIN SELECT RAISE(ABORT,'refused'); END")
        for text in (question, "What is the minimum requirement?", "What are the responsibilities of the SOR for a grant?"):
            response = self.ask(question=text)
            self.assertEqual((response.status_code, response.json()), (503, {"detail": "decision-release-unavailable"}))

    def test_a_deleted_publication_record_is_only_counted(self):
        self.ask(question="What are functional standards?")
        evidence = json.loads(self.records("evidence")[0][0])
        document, version, _ = evidence[0].split("_")
        view = lambda role: self.client.get("/decision-audit", headers=self.headers(role)).json()["decisions"][0]
        self.assertEqual([view(role)["evidence"] for role in ("auditor", "admin")], [evidence] * 2)
        self.catalog.mutate(self.actor("admin"), "delete", uuid4().hex, doc=document, version=version)
        kept = [chunk for chunk in evidence if not chunk.startswith(document)]
        for role in ("auditor", "admin"):
            self.assertEqual((view(role)["evidence"], view(role)["restricted_evidence"]), (kept, len(evidence) - len(kept)))
        self.assertEqual(json.loads(self.records("evidence")[0][0]), evidence)
        for role in ("auditor", "admin"):
            response = self.client.get("/catalog-audit", headers=self.headers(role))
            event = response.json()["events"][0]
            self.assertEqual((event["action"], event["actor"], event["restricted_details"]), ("delete", "op08-pilot-admin", True))
            for hidden in (document, version):
                self.assertNotIn(hidden, response.text)


class EarlierProfiles(unittest.TestCase):
    """The workstation profiles that stream an answer save their trace before run_query returns it."""

    def test_a_trace_is_synced_and_a_failed_one_ends_the_stream_without_an_answer(self):
        class Response:
            query_id, user_role, reason_code, source_traces = "q", "public", "r", []
            final_decision = type("Decision", (), {"value": "answer"})
            pipeline_stages = {"release": {"timings_ms": {}}}
        with TemporaryDirectory() as directory, patch.object(audit_logger.os, "fsync", wraps=os.fsync) as synced:
            audit_logger.AuditLogger(directory).log_rag_response(Response)
            synced.assert_called_once()
            self.assertEqual(json.loads((Path(directory) / "decision-trace.jsonl").read_text())["query_id"], "q")
        with patch.object(audit_logger, "RELEASE_MODE", True), self.assertRaisesRegex(RuntimeError, "operational catalog"):
            audit_logger.AuditLogger()

        async def stream():
            request = type("Request", (), {"state": type("State", (), {"request_id": "r"})})
            return [json.loads(event["data"]) async for event in main._stream_query_events(
                request, main.QueryRequest(question="x"), main.Principal("op", "public"))]
        with patch.object(main, "run_query", side_effect=OSError(28, "No space left on device")), \
                patch.object(main, "_legacy_store"), patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": ""}):
            self.assertEqual([event["type"] for event in asyncio.run(stream())], ["status", "error"])


if __name__ == "__main__":
    unittest.main()
