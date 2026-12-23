"""OBJ05-CLOSURE-02: partial-answer transparency and authentic provenance preservation.

Three kinds of check:

* ``CompletenessContrasts`` exercises ``PublicCorpusAssessor`` on small invented documents, in contrasting pairs, to
  show that ``complete`` is recorded only when the whole matched section is released and that every kind of
  omission is disclosed.
* ``CompletenessContract`` checks the trusted runtime mapping from final decision to answer scope, including the
  corpora that make no completeness claim.
* ``PublicCorpusFinal`` runs the real API over disposable copies of the published GOV.UK snapshot, for the
  CR-01/CR-02 partial answers and for reclassification of authentic records.

These are application-integration checks on development cases, not research results.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from enterprise import public_corpus
from enterprise.catalog import APPROVED_PROVENANCE, Catalog, Source, get_roles_for_authority, hash_bytes
from enterprise.public_answering import MAX_ITEMS, PublicCorpusAssessor
from models import DecisionType, DocumentMetadata, RetrievedDocument

TODAY = date(2026, 12, 22)


def chunk(doc, index, text, title):
    extra = {"effective_from": None, "effective_until": None, "governance_version": f"{doc}-v1",
             "date_basis": "publication_revision", "publication_revision": "2025-01-10"}
    meta = DocumentMetadata(doc, f"{doc}-{index}", "public", f"{doc}.txt", "txt", index, len(text),
                            version=f"{doc}-v1", title=title, allowed_roles=["public"], extra=extra)
    return RetrievedDocument(f"{doc}-{index}", text, 0.5, meta)


def assess(question, documents, authorized=None):
    assessor = PublicCorpusAssessor(authorized if authorized is not None else list(documents), as_of=TODAY)
    return assessor, assessor.assess(question, tuple(documents))


def reasons(assessor):
    return [omission["reason"] for omission in assessor.coverage["omissions"]]


class CompletenessContrasts(unittest.TestCase):
    TITLE = "Cost Standard §3 Exclusions"

    def items(self, count):
        return "\n".join(f"- excluded cost category number {n};" for n in range(1, count + 1))

    def test_whole_short_section_is_complete(self):
        document = chunk("cost", 0, "# Exclusions\nHospitality costs are never eligible for funding.\n# Payments\n"
                         "Payments follow approved claims.", self.TITLE)
        assessor, result = assess("What are the exclusions?", [document])
        self.assertEqual(result.status, "sufficient")
        self.assertEqual(assessor.coverage["status"], "complete")
        self.assertEqual(assessor.coverage["omissions"], [])
        self.assertEqual(assessor.coverage["sources"], [])

    def test_whole_list_section_is_complete_but_trailing_text_is_not(self):
        body = "# Exclusions\nThe following costs are excluded:\n- hospitality;\n- political lobbying."
        complete = chunk("cost", 0, body + "\n# Payments\nPayments follow approved claims.", self.TITLE)
        assessor, _ = assess("What are the exclusions?", [complete])
        self.assertEqual(assessor.coverage["status"], "complete")
        trailing = chunk("cost", 0, body + "\nNote: the list above is not exhaustive.", self.TITLE)
        assessor, result = assess("What are the exclusions?", [trailing])
        self.assertEqual([p.text for p in result.passages],
                         ["The following costs are excluded:", "hospitality;", "political lobbying."])
        self.assertEqual((assessor.coverage["status"], reasons(assessor)), ("partial", ["section_continues"]))

    def test_list_longer_than_the_bound_is_disclosed_with_its_size(self):
        text = (f"# Exclusions\nGrant funds are subject to these rules. The following costs are excluded:\n"
                f"{self.items(MAX_ITEMS + 3)}\nOther costs need approval by the board.")
        document = chunk("cost", 0, text, self.TITLE)
        assessor, result = assess("What are the exclusions?", [document])
        self.assertEqual(result.status, "sufficient")
        self.assertEqual([p.text for p in result.passages], ["Grant funds are subject to these rules."])
        self.assertEqual(reasons(assessor), ["list_exceeds_bounds", "section_continues"])
        omission = assessor.coverage["omissions"][0]
        self.assertEqual((omission["list_items"], omission["list_items_counted_to_end"]), (MAX_ITEMS + 3, True))
        self.assertIn(f"list of {MAX_ITEMS + 3} items", omission["message"])
        self.assertNotIn("excluded cost category", json.dumps(assessor.coverage))  # describes, never quotes

    def test_list_within_the_item_bound_but_over_the_character_bound_is_disclosed(self):
        long_items = "\n".join(f"- category {n}: " + "a lengthy description of an excluded cost " * 6 + ";"
                               for n in range(1, 7))
        text = f"# Exclusions\nFunding rules apply to all grants. The following costs are excluded:\n{long_items}"
        assessor, result = assess("What are the exclusions?", [chunk("cost", 0, text, self.TITLE)])
        self.assertEqual([p.text for p in result.passages], ["Funding rules apply to all grants."])
        self.assertEqual(reasons(assessor), ["list_exceeds_bounds"])

    def test_length_bound_is_disclosed_only_when_text_remains(self):
        three = ("# Scope\nThe policy covers all staff travel. It excludes all personal travel by staff. "
                 "It applies to contractors on site.")
        assessor, result = assess("What is the scope?", [chunk("travel", 0, three, "Travel Policy §2 Scope")])
        self.assertEqual((len(result.passages), assessor.coverage["status"]), (3, "complete"))
        five = three + " It applies to overseas travel as well. It is reviewed by the board every year."
        assessor, result = assess("What is the scope?", [chunk("travel", 0, five, "Travel Policy §2 Scope")])
        self.assertEqual(len(result.passages), 3)
        self.assertEqual((assessor.coverage["status"], reasons(assessor)), ("partial", ["length_bound"]))

    def test_unquotable_text_after_released_sentences_is_disclosed(self):
        text = "# Scope\nThe policy covers all staff travel. It excludes (most personal travel."
        assessor, result = assess("What is the scope?", [chunk("travel", 0, text, "Travel Policy §2 Scope")])
        self.assertEqual([p.text for p in result.passages], ["The policy covers all staff travel."])
        self.assertEqual(reasons(assessor), ["unquotable_text"])

    def test_section_end_must_be_known_for_completeness(self):
        head = chunk("travel", 0, "# Scope\nThe policy covers all staff travel.", "Travel Policy §2 Scope")
        tail = chunk("travel", 1, "It also covers contractors on site.", "Travel Policy §2 Scope")
        assessor, result = assess("What is the scope?", [head], authorized=[head, tail])
        self.assertEqual(result.status, "sufficient")
        self.assertEqual(reasons(assessor), ["section_not_fully_visible"])
        # The unretrieved part of the section is offered for reading in full, from the caller's authorized view.
        self.assertEqual([s["chunk_id"] for s in assessor.coverage["sources"]], ["travel-0", "travel-1"])
        nxt = chunk("travel", 1, "# Payments\nPayments follow approved claims.", "Travel Policy §3 Payments")
        assessor, _ = assess("What is the scope?", [head], authorized=[head, nxt])
        self.assertEqual(assessor.coverage["status"], "complete")
        assessor, _ = assess("What is the scope?", [head], authorized=[head])
        self.assertEqual(assessor.coverage["status"], "complete")  # the last chunk of the record

    def test_list_whose_end_is_not_visible_is_counted_as_a_lower_bound(self):
        first = chunk("cost", 0, "# Exclusions\nThe rules apply to all grants. The following costs are excluded:\n"
                      "- hospitality;\n- lobbying;", self.TITLE)
        rest = chunk("cost", 1, "- interest on loans.", self.TITLE)
        assessor, result = assess("What are the exclusions?", [first], authorized=[first, rest])
        self.assertEqual([p.text for p in result.passages], ["The rules apply to all grants."])
        omission = assessor.coverage["omissions"][0]
        self.assertEqual((omission["reason"], omission["list_items"], omission["list_items_counted_to_end"]),
                         ("list_end_not_visible", 2, False))
        self.assertIn("at least 2 items", omission["message"])

    def test_withheld_assessments_carry_no_coverage(self):
        first = chunk("a", 0, "# Scope\nAlpha covers travel by rail only.", "Alpha Guide §2 Scope")
        second = chunk("b", 0, "# Scope\nBeta covers travel by air only.", "Beta Guide §2 Scope")
        assessor, result = assess("What is the scope?", [first, second])
        self.assertEqual(result.status, "uncertain")
        self.assertIsNone(assessor.coverage)
        assessor, result = assess("What is the current scope?", [first])
        self.assertEqual(result.status, "uncertain")
        self.assertIsNone(assessor.coverage)


class CompletenessContract(unittest.TestCase):
    """The trusted runtime mapping from final decision to answer scope."""

    @staticmethod
    def response(decision, text="", release=None):
        return SimpleNamespace(final_decision=decision, response_text=text,
                               pipeline_stages={"release": release or {}})

    def test_withheld_decisions(self):
        from enterprise.runtime import completeness
        self.assertEqual(completeness(self.response(DecisionType.REFUSE), None)["status"], "refused")
        flagged = self.response(DecisionType.FLAG, release={"clarification": {"candidates": ["A", "B"]}})
        self.assertEqual(completeness(flagged, None)["status"], "clarification_required")
        temporal = self.response(DecisionType.FLAG, release={"applicability": {"kind": "temporal"}})
        self.assertEqual(completeness(temporal, None)["status"], "clarification_required")
        self.assertEqual(completeness(self.response(DecisionType.FLAG), None)["status"], "review_required")
        for status in ("refused", "review_required"):
            result = completeness(self.response(DecisionType.REFUSE if status == "refused" else DecisionType.FLAG), None)
            self.assertEqual((result["omissions"], result["sources"], result["message"]), ([], [], None))

    def test_other_corpora_make_no_completeness_claim(self):
        from enterprise.runtime import completeness
        result = completeness(self.response(DecisionType.ANSWER, "Based on the retrieved evidence:\n- x [Document 1]"),
                              None)
        self.assertEqual(result["status"], "not_assessed")

    def test_statements_removed_after_assessment_are_never_described_as_complete(self):
        from enterprise.runtime import completeness
        assessor = SimpleNamespace(released=["First statement.", "Second statement."],
                                   coverage={"status": "complete", "basis": "matched_section", "message": "whole",
                                             "omissions": [], "sources": [], "more_sources": 0})
        whole = "Based on the retrieved evidence:\n- First statement. [Document 1]\n- Second statement. [Document 1]"
        self.assertEqual(completeness(self.response(DecisionType.ANSWER, whole), assessor)["status"], "complete")
        cut = "Based on the retrieved evidence:\n- First statement. [Document 1]"
        result = completeness(self.response(DecisionType.ANSWER, cut), assessor)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["omissions"][-1]["reason"], "claims_removed_by_verification")
        self.assertEqual(assessor.coverage["omissions"], [])  # the assessor's record is not mutated


def publish_copy(directory: Path) -> Catalog:
    catalog = Catalog(directory / "catalog.sqlite")
    catalog.initialize()
    public_corpus.publish(catalog)
    return catalog


class PublicCorpusFinal(unittest.TestCase):
    ROLES = ("public", "employee", "manager", "auditor", "admin")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.catalog = publish_copy(Path(self.tmp.name))
        self.tokens = {role: self.catalog.rotate(f"op08-obj05f-{role}", role) for role in self.ROLES}
        from api.main import app
        self.addCleanup(app.dependency_overrides.clear)
        for item in (patch.dict(os.environ, {"GOVERNED_RAG_PROFILE": "operation08"}),
                     patch("enterprise.catalog.DATABASE", self.catalog.file),
                     patch("enterprise.runtime.enabled", return_value=False),
                     patch("enterprise.catalog.Catalog.rate", lambda *args, **kwargs: None)):
            item.start()
            self.addCleanup(item.stop)
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def headers(self, role):
        return {"Authorization": "Bearer " + self.tokens[role]}

    def ask(self, role, question):
        response = self.client.post("/query", json={"question": question}, headers=self.headers(role))
        self.assertEqual(response.status_code, 200, response.text)
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        return frames[-1], "".join(f.get("content", "") for f in frames if f.get("type") == "chunk"), response.text

    def record(self, key):
        doc = hash_bytes(f"{public_corpus.PUBLIC_CORPUS_ID}/{key}".encode())[:32]
        with self.catalog.transaction() as db:
            return dict(db.execute("""SELECT v.* FROM documents d JOIN versions v ON v.id=d.current_version
                                      WHERE d.id=?""", (doc,)).fetchone())

    def reclassify(self, row, authority, role="admin"):
        return self.client.post("/catalog", headers=self.headers(role), json={
            "operation": "reclassify", "document_id": row["doc_id"], "version_id": row["id"], "authority": authority})

    # Correction A ---------------------------------------------------------------------------------------------

    def test_cr01_cr02_partial_answers_are_disclosed_end_to_end(self):
        for question in ("What are the responsibilities of the senior officer responsible for a grant?",
                         "What are the responsibilities of the SOR for a grant?"):
            terminal, answer, _ = self.ask("manager", question)
            self.assertEqual(terminal["decision"], "answer")
            self.assertIn("letter of appointment", answer)
            scope = terminal["governance"]["completeness"]
            self.assertEqual(scope["status"], "partial")
            self.assertEqual(scope["omissions"][0]["reason"], "list_exceeds_bounds")
            self.assertEqual((scope["omissions"][0]["list_items"], scope["omissions"][0]["list_items_counted_to_end"]),
                             (13, True))
            self.assertIn("section_continues", [o["reason"] for o in scope["omissions"]])
            cited = {trace["chunk_id"].rsplit("_", 1)[0] for trace in terminal["retrieval_metadata"]}
            self.assertEqual(len(cited), 1)
            self.assertEqual({source["chunk_id"].rsplit("_", 1)[0] for source in scope["sources"]}, cited)
            for source in scope["sources"]:
                excerpt = self.client.get("/catalog-citation", headers=self.headers("manager"),
                                          params={"chunk_id": source["chunk_id"]})
                self.assertEqual(excerpt.status_code, 200)
            bodies = " ".join(self.client.get("/catalog-citation", headers=self.headers("manager"),
                                              params={"chunk_id": s["chunk_id"]}).json()["body"]
                              for s in scope["sources"])
            self.assertIn("funded by UK Government Branding Manual", bodies)  # the 13th item is readable in full
            # The same section is not readable by a role outside the simulated management class.
            self.assertEqual(self.client.get("/catalog-citation", headers=self.headers("public"),
                                             params={"chunk_id": scope["sources"][0]["chunk_id"]}).status_code, 404)

    def test_complete_answers_receive_no_partial_notice(self):
        for role, question in (("manager", "What are the ineligible expenditure categories?"),
                               ("manager", "What is the minimum requirement for grant agreements?"),
                               ("employee", "What are the pensions?")):
            terminal, answer, _ = self.ask(role, question)
            self.assertEqual(terminal["decision"], "answer", question)
            scope = terminal["governance"]["completeness"]
            self.assertEqual((scope["status"], scope["omissions"], scope["sources"]), ("complete", [], []), question)

    def test_clarification_refusal_and_contract_on_every_terminal(self):
        expected = {("manager", "What is the minimum requirement?"): ("flag", "clarification_required"),
                    ("manager", "What is the current minimum requirement?"): ("flag", "clarification_required"),
                    ("public", "What are the responsibilities of the SOR for a grant?"): ("refuse", "refused"),
                    ("manager", "What is the cyber insurance excess?"): ("refuse", "refused")}
        keys = {"status", "basis", "message", "omissions", "sources", "more_sources"}
        for (role, question), (decision, status) in expected.items():
            terminal, answer, raw = self.ask(role, question)
            scope = terminal["governance"]["completeness"]
            self.assertEqual((terminal["decision"], scope["status"]), (decision, status), question)
            self.assertEqual(set(scope), keys)
            self.assertEqual((scope["omissions"], scope["sources"]), ([], []))
            self.assertEqual(answer, "")
        # The unauthorized request names nothing from the management-class section.
        _, _, raw = self.ask("public", "What are the responsibilities of the SOR for a grant?")
        for leaked in ("letter of appointment", "423590b113fddb3b0980307156ef7323", "Senior Officer Responsible",
                       "list_exceeds_bounds"):
            self.assertNotIn(leaked, raw)

    # Correction B ---------------------------------------------------------------------------------------------

    def test_reclassification_preserves_authentic_provenance_and_lineage(self):
        before = self.record("grants-mr01-senior-officer-s06")
        self.assertTrue(before["provenance"].startswith("Authentic public source: UK Government"))
        response = self.reclassify(before, "public")
        self.assertEqual(response.status_code, 200, response.text)
        after = self.record("grants-mr01-senior-officer-s06")
        self.assertNotEqual(after["id"], before["id"])
        self.assertEqual(after["predecessor"], before["id"])
        for field in ("provenance", "checksum", "content", "filename", "title", "scope", "effective", "expires",
                      "series", "source_version", "supersedes_source_version", "chunk_count"):
            self.assertEqual(after[field], before[field], field)
        self.assertEqual((after["authority"], json.loads(after["acl"])),
                         ("public", get_roles_for_authority("public")))
        with self.catalog.transaction() as db:
            chunks = [tuple(r) for r in db.execute("SELECT pos,body,checksum FROM chunks WHERE version_id=? ORDER BY pos",
                                                   (after["id"],))]
            prior = [tuple(r) for r in db.execute("SELECT pos,body,checksum FROM chunks WHERE version_id=? ORDER BY pos",
                                                  (before["id"],))]
            audit = db.execute("""SELECT action,document_id,version_id,previous_authority,resulting_authority,result
                                  FROM mutations WHERE action='reclassify'""").fetchall()
        self.assertEqual(chunks, prior)
        self.assertEqual([tuple(a) for a in audit],
                         [("reclassify", before["doc_id"], after["id"], "management", "public", "committed")])

        rows = {row["document_id"]: row for row in
                self.client.get("/catalog", headers=self.headers("public")).json()["documents"]}
        row = rows[before["doc_id"]]
        self.assertEqual(row["provenance"], before["provenance"])
        self.assertEqual(row["date_basis"], "publication_revision")
        detail = row["provenance_detail"]
        self.assertEqual((detail["origin"], detail["publication_access_class"], detail["classification"],
                          detail["classification_changed"]), ("authentic_public", "management", "public", True))
        self.assertIn("https://www.gov.uk/government/publications/government-functional-standard-govs-015-grants",
                      detail["source"])
        self.assertNotIn("simulated access class", detail["source"])
        self.assertNotIn("operator-synthetic-local", json.dumps(rows))

        history = self.client.get("/catalog-history", headers=self.headers("admin"),
                                  params={"document_id": before["doc_id"]}).json()["versions"]
        self.assertEqual([(v["state"], v["provenance"], v["provenance_detail"]["origin"]) for v in history],
                         [("active", before["provenance"], "authentic_public"),
                          ("retired", before["provenance"], "authentic_public")])

        new_chunk, old_chunk = f"{before['doc_id']}_{after['id']}_000", f"{before['doc_id']}_{before['id']}_000"
        citation = self.client.get("/catalog-citation", headers=self.headers("public"), params={"chunk_id": new_chunk})
        self.assertEqual(citation.status_code, 200)
        self.assertEqual(citation.json()["provenance"], before["provenance"])
        self.assertTrue(citation.json()["provenance_detail"]["classification_changed"])
        self.assertEqual(self.client.get("/catalog-citation", headers=self.headers("admin"),
                                         params={"chunk_id": old_chunk}).status_code, 404)

        # Access follows the new classification; the released answer cites the new version and its provenance.
        terminal, answer, _ = self.ask("public", "What are the responsibilities of the SOR for a grant?")
        self.assertEqual(terminal["decision"], "answer")
        self.assertTrue(all(t["chunk_id"].startswith(f"{before['doc_id']}_{after['id']}_")
                            for t in terminal["retrieval_metadata"]))
        self.assertEqual(terminal["governance"]["completeness"]["status"], "partial")

        # Moving back to the publication class keeps the same provenance and reports no change.
        again = self.reclassify(after, "management")
        self.assertEqual(again.status_code, 200, again.text)
        final = self.record("grants-mr01-senior-officer-s06")
        self.assertEqual((final["provenance"], final["predecessor"]), (before["provenance"], after["id"]))
        row = {r["document_id"]: r for r in self.client.get("/catalog", headers=self.headers("manager"))
               .json()["documents"]}[before["doc_id"]]
        self.assertFalse(row["provenance_detail"]["classification_changed"])
        terminal, _, _ = self.ask("public", "What are the responsibilities of the SOR for a grant?")
        self.assertEqual(terminal["decision"], "refuse")

    def test_restricting_an_authentic_record_withdraws_it_without_changing_its_source(self):
        before = self.record("grants-mr06-agreements-s08")
        terminal, _, _ = self.ask("manager", "What are the ineligible expenditure categories?")
        self.assertEqual(terminal["decision"], "answer")
        self.assertEqual(self.reclassify(before, "strategic").status_code, 200)
        after = self.record("grants-mr06-agreements-s08")
        self.assertEqual(after["provenance"], before["provenance"])
        terminal, answer, raw = self.ask("manager", "What are the ineligible expenditure categories?")
        self.assertNotEqual(terminal["decision"], "answer")
        self.assertNotIn(after["id"], raw)
        self.assertNotIn(before["doc_id"], json.dumps(self.client.get("/catalog", headers=self.headers("manager")).json()))

    def test_rejected_reclassifications_leave_provenance_and_state_unchanged(self):
        before = self.record("grants-mr01-senior-officer-s06")
        with self.catalog.transaction() as db:
            generation = db.execute("SELECT generation FROM catalog_state").fetchone()[0]
            versions = db.execute("SELECT COUNT(*) FROM versions").fetchone()[0]
        self.assertEqual(self.reclassify(before, "public", role="manager").status_code, 403)
        self.assertEqual(self.reclassify(before, "not-a-class").status_code, 422)
        stale = dict(before, id="0" * 32)
        self.assertEqual(self.reclassify(stale, "public").status_code, 409)
        with self.catalog.transaction(write=True) as db:
            db.execute("""CREATE TRIGGER withhold_reclassification_audit BEFORE INSERT ON mutations
                          WHEN NEW.action='reclassify' AND NEW.result='committed'
                          BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
        self.assertEqual(self.reclassify(before, "public").status_code, 503)
        with self.catalog.transaction(write=True) as db:
            db.execute("DROP TRIGGER withhold_reclassification_audit")
        self.assertEqual(self.record("grants-mr01-senior-officer-s06"), before)
        with self.catalog.transaction() as db:
            self.assertEqual(db.execute("SELECT generation FROM catalog_state").fetchone()[0], generation)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM versions").fetchone()[0], versions)
            rejected = db.execute("SELECT COUNT(*) FROM mutations WHERE action='reclassify' AND result='rejected'"
                                  ).fetchone()[0]
        self.assertEqual(rejected, 3)

    def test_operator_and_replaced_records_keep_operator_provenance(self):
        upload = self.client.post("/catalog", headers=self.headers("admin"), json={
            "operation": "create", "filename": "local-note.txt", "title": "Local note", "authority": "employee",
            "scope": "operator", "effective": "2026-01-01",
            "content_b64": __import__("base64").b64encode(b"# Note\nThe local note applies to visitors only.").decode()})
        self.assertEqual(upload.status_code, 200, upload.text)
        created = upload.json()
        moved = self.client.post("/catalog", headers=self.headers("admin"), json={
            "operation": "reclassify", "document_id": created["document_id"], "version_id": created["version_id"],
            "authority": "public"})
        self.assertEqual(moved.status_code, 200, moved.text)
        with self.catalog.transaction() as db:
            row = db.execute("SELECT provenance,authority FROM versions WHERE id=?", (moved.json()["version_id"],)).fetchone()
        self.assertEqual(tuple(row), ("operator-synthetic-local", "public"))
        rows = {r["document_id"]: r for r in self.client.get("/catalog", headers=self.headers("admin")).json()["documents"]}
        self.assertEqual(rows[created["document_id"]]["provenance_detail"]["origin"], "operator_local")
        self.assertIsNone(rows[created["document_id"]]["provenance_detail"]["classification_changed"])
        # Replacing an authentic record's content is operator authorship, so the new content is not labelled authentic.
        before = self.record("grants-mr10-training-s02")
        replaced = self.client.post("/catalog", headers=self.headers("admin"), json={
            "operation": "replace", "document_id": before["doc_id"], "version_id": before["id"],
            "filename": before["filename"], "title": before["title"], "authority": before["authority"],
            "scope": before["scope"], "effective": "2026-12-01",
            "content_b64": __import__("base64").b64encode(b"# Minimum Requirement\nLocal replacement text.").decode()})
        self.assertEqual(replaced.status_code, 200, replaced.text)
        after = self.record("grants-mr10-training-s02")
        self.assertEqual((after["provenance"], after["predecessor"], after["source_version"]),
                         ("operator-synthetic-local", before["id"], None))


class CuratedSyntheticReclassification(unittest.TestCase):
    """The curated synthetic marker certifies curated hosted vectors, which a reclassified version lacks."""

    def test_curated_marker_is_not_carried_and_answers_make_no_completeness_claim(self):
        from api.main import app
        from modern_rag.index import PREPROCESSING
        from modern_rag.providers import DIMENSIONS, EMBED
        with tempfile.TemporaryDirectory() as directory:
            catalog = Catalog(Path(directory) / "catalog.sqlite")
            catalog.initialize()
            source = Source("handover.txt", "Service handover circular", "public", "service", "2025-01-01", None,
                            b"Handover period: 5 days", provenance=APPROVED_PROVENANCE)
            with catalog.transaction(write=True) as db:
                db.execute("INSERT INTO documents VALUES(?,?,NULL,0,'fixture',1,'fixture',1)", ("1" * 32, source.filename))
                version = catalog.insert_version(db, "1" * 32, source, "fixture",
                                                 dense=[[1.0] + [0.0] * (DIMENSIONS - 1)])
                db.execute("UPDATE documents SET current_version=? WHERE id=?", (version, "1" * 32))
                db.execute("UPDATE catalog_state SET dense_model=?,dense_dimension=?,preprocessing=?",
                           (EMBED, DIMENSIONS, PREPROCESSING))
            tokens = {role: catalog.rotate(f"op08-cur-{role}", role) for role in ("admin", "public")}
            with patch.dict(os.environ, {"GOVERNED_RAG_PROFILE": "operation08"}), \
                    patch("enterprise.catalog.DATABASE", catalog.file), \
                    patch("enterprise.runtime.enabled", return_value=False), TestClient(app) as client:
                query = client.post("/query", headers={"Authorization": "Bearer " + tokens["public"]},
                                    json={"question": "What is the handover period?"})
                terminal = [json.loads(l[6:]) for l in query.text.splitlines() if l.startswith("data: ")][-1]
                self.assertEqual(terminal["decision"], "answer")
                self.assertEqual(terminal["governance"]["completeness"]["status"], "not_assessed")
                moved = client.post("/catalog", headers={"Authorization": "Bearer " + tokens["admin"]}, json={
                    "operation": "reclassify", "document_id": "1" * 32, "version_id": version, "authority": "employee"})
                self.assertEqual(moved.status_code, 200, moved.text)
            with catalog.transaction() as db:
                row = db.execute("SELECT provenance,predecessor FROM versions WHERE id=?",
                                 (moved.json()["version_id"],)).fetchone()
            self.assertEqual(tuple(row), ("operator-synthetic-local", version))


if __name__ == "__main__":
    unittest.main()
