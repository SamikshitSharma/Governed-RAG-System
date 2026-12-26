"""OBJ05-CLOSURE-01: temporal applicability, ambiguity and bounded extraction for the public corpus profile.

Two kinds of check:

* ``AssessorContrasts`` exercises ``PublicCorpusAssessor`` on small invented documents (not the GOV.UK corpus), in
  contrasting pairs, to show the behaviour follows from document structure rather than from known questions.
* ``PublicCorpusRemediation`` runs the real API over a disposable copy of the published public snapshot.

These are application-integration checks on development cases, not research results.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from enterprise import public_corpus
from enterprise.catalog import Catalog, hash_bytes
from enterprise.public_answering import PublicCorpusAssessor
from evidence_governance import verbatim
from models import DocumentMetadata, RetrievedDocument

TODAY = date(2026, 12, 21)


def chunk(doc, index, text, title, effective=None, revision=None):
    extra = {"effective_from": effective, "effective_until": None, "governance_version": f"{doc}-v1"}
    if revision:
        extra.update(date_basis="publication_revision", publication_revision=revision)
    meta = DocumentMetadata(doc, f"{doc}-{index}", "public", f"{doc}.txt", "txt", index, len(text),
                            version=f"{doc}-v1", title=title, allowed_roles=["public"], extra=extra)
    return RetrievedDocument(f"{doc}-{index}", text, 0.5, meta)


def assess(question, documents, authorized=None):
    assessor = PublicCorpusAssessor(authorized if authorized is not None else list(documents), as_of=TODAY)
    return assessor, assessor.assess(question, tuple(documents))


class AssessorContrasts(unittest.TestCase):
    TRAVEL = chunk("travel", 0, "# Scope\n4. This policy covers all staff travel booked through the agency. "
                   "It excludes personal travel.", "Travel Policy §2 Scope", revision="2025-01-10")
    LEAVE = chunk("leave", 0, "# Scope\nThis policy covers annual and parental leave for permanent staff.",
                  "Leave Policy §2 Scope", revision="2025-03-02")

    def assertVerbatim(self, result, documents):
        entries = {document.chunk_id: document for document in documents}
        self.assertTrue(result.passages)
        for passage in result.passages:
            self.assertTrue(verbatim(passage.text, entries[passage.chunk_id]), passage.text)

    def test_current_question_without_effective_date_is_not_determined(self):
        assessor, result = assess("What is the current scope of the travel policy?", [self.TRAVEL])
        self.assertEqual((result.status, result.reason_code), ("uncertain", "source_metadata_uncertain"))
        self.assertEqual(result.passages, ())
        self.assertEqual(assessor.applicability["kind"], "temporal_applicability_unestablished")
        self.assertEqual(assessor.applicability["sources"],
                         [{"title": "Travel Policy §2 Scope", "publication_revision": "2025-01-10"}])

    def test_same_question_without_time_qualifier_reports_publication_text(self):
        assessor, result = assess("What is the scope of the travel policy?", [self.TRAVEL])
        self.assertEqual(result.status, "sufficient")
        self.assertEqual(assessor.applicability["kind"], "publication_statement")
        self.assertVerbatim(result, [self.TRAVEL])

    def test_stated_effective_date_still_supports_current_question(self):
        stated = chunk("travel", 0, self.TRAVEL.text, "Travel Policy §2 Scope", effective="2025-01-01")
        assessor, result = assess("What is the current scope of the travel policy?", [stated])
        self.assertEqual(result.status, "sufficient")
        self.assertIsNone(assessor.applicability)

    def test_revision_recorded_as_effective_is_neutralised(self):
        mislabelled = chunk("travel", 0, self.TRAVEL.text, "Travel Policy §2 Scope", effective="2025-01-10",
                            revision="2025-01-10")
        _, result = assess("What is the latest scope of the travel policy?", [mislabelled])
        self.assertEqual(result.reason_code, "source_metadata_uncertain")

    def test_other_time_qualifiers_are_temporal(self):
        for question in ("What is the scope of the travel policy now?", "What was the scope of the travel policy in 2020?",
                         "What is the scope of the travel policy in Q1 2025?", "What is the scope of the travel policy in force?"):
            _, result = assess(question, [self.TRAVEL])
            self.assertEqual(result.reason_code, "source_metadata_uncertain", question)

    def test_repeated_heading_is_ambiguous_and_names_authorized_candidates(self):
        assessor, result = assess("What is the scope?", [self.TRAVEL, self.LEAVE])
        self.assertEqual((result.status, result.reason_code), ("uncertain", "unsupported_request"))
        self.assertEqual(assessor.clarification["candidates"], ["Leave Policy §2 Scope", "Travel Policy §2 Scope"])

    def test_heading_repeated_outside_retrieved_context_is_still_ambiguous(self):
        assessor, result = assess("What is the scope?", [self.TRAVEL], authorized=[self.TRAVEL, self.LEAVE])
        self.assertEqual(result.status, "uncertain")
        self.assertIn("Leave Policy §2 Scope", assessor.clarification["candidates"])

    def test_unauthorized_repetition_is_neither_named_nor_ambiguous(self):
        assessor, result = assess("What is the scope?", [self.TRAVEL], authorized=[self.TRAVEL])
        self.assertEqual(result.status, "sufficient")
        self.assertIsNone(assessor.clarification)

    def test_publication_named_in_question_resolves_ambiguity(self):
        _, result = assess("What is the scope of the leave policy?", [self.TRAVEL, self.LEAVE])
        self.assertEqual(result.status, "sufficient")
        self.assertEqual({p.chunk_id for p in result.passages}, {"leave-0"})

    def test_unknown_qualifier_does_not_pick_a_section(self):
        _, result = assess("What is the scope of the pension policy?", [self.TRAVEL, self.LEAVE])
        self.assertEqual(result.status, "insufficient")

    def test_long_numbered_paragraph_is_read_as_whole_sentences(self):
        text = ("# Retention\n12. Records shall be kept for six years. Records about minors shall be kept until the "
                "subject is 25 (or longer where litigation is pending). Every disposal shall be logged centrally. "
                "Exceptions require approval from the records officer.")
        document = chunk("records", 0, text, "Records Standard §4 Retention")
        _, result = assess("What is the retention?", [document])
        self.assertEqual([p.text for p in result.passages], [
            "Records shall be kept for six years.",
            "Records about minors shall be kept until the subject is 25 (or longer where litigation is pending).",
            "Every disposal shall be logged centrally."])
        self.assertVerbatim(result, [document])

    def test_acronym_defined_in_evidence_links_question_to_heading(self):
        intro = chunk("dp", 0, "# Overview\nEach agency appoints a data protection officer (DPO) to advise on data.",
                      "Data Standard §1 Overview")
        duties = chunk("dp", 1, "# Duties of the DPO\nThe officer must review every new data-sharing agreement.",
                       "Data Standard §1 Overview")
        _, result = assess("What are the duties of the data protection officer?", [intro, duties])
        self.assertEqual(result.status, "sufficient")
        _, undefined = assess("What are the duties of the data protection officer?", [duties])
        self.assertEqual(undefined.status, "insufficient")

    def test_sentence_continued_from_an_absent_chunk_is_not_quoted(self):
        head = chunk("board", 0, "# Governance\nEach agency reports quarterly to the Audit", "Board Guide §1 Governance")
        tail = chunk("board", 1, "Board is the final approver of all budgets.", "Board Guide §1 Governance")
        _, result = assess("What is the board?", [tail], authorized=[head, tail])
        self.assertEqual(result.status, "insufficient")
        whole = chunk("board", 1, "The Board is the final approver of all budgets.", "Board Guide §1 Governance")
        head_complete = chunk("board", 0, "# Governance\nEach agency reports quarterly.", "Board Guide §1 Governance")
        _, result = assess("What is the board?", [whole], authorized=[head_complete, whole])
        self.assertEqual(result.status, "sufficient")

    def test_lists_are_released_only_when_complete(self):
        intro = "# Exclusions\nThe following costs are excluded:\n- hospitality;\n- political lobbying;"
        complete = chunk("costs", 0, intro + "\n- interest on loans.\nOther costs need approval.",
                         "Cost Standard §3 Exclusions")
        _, result = assess("What are the exclusions?", [complete])
        self.assertEqual([p.text for p in result.passages],
                         ["The following costs are excluded:", "hospitality;", "political lobbying;",
                          "interest on loans."])
        first = chunk("costs", 0, intro, "Cost Standard §3 Exclusions")
        rest = chunk("costs", 1, "- interest on loans.", "Cost Standard §3 Exclusions")
        _, cut = assess("What are the exclusions?", [first], authorized=[first, rest])
        self.assertEqual(cut.status, "insufficient")

    def test_enumerated_list_is_quoted_with_its_markers(self):
        text = ("# Criteria\n9. Each application is scored against:\ni. eligibility: whether the applicant may apply;\n"
                "ii. quality: how well the proposal meets the brief.\n10. Scores are moderated by a second assessor.")
        document = chunk("crit", 0, text, "Funding Rules §5 Criteria")
        _, result = assess("What are the criteria?", [document])
        self.assertEqual([p.text for p in result.passages], [
            "Each application is scored against:", "i. eligibility: whether the applicant may apply;",
            "ii. quality: how well the proposal meets the brief."])
        self.assertVerbatim(result, [document])

    def test_repeated_heading_without_quotable_text_is_still_ambiguous(self):
        first = chunk("a", 0, "# Key points\n## Budget\nBudgets are set yearly by the board.", "Alpha Guide §3 Key points")
        second = chunk("b", 0, "# Key points\n## Staffing\nStaffing plans are reviewed monthly.", "Beta Guide §3 Key points")
        assessor, result = assess("What are the key points?", [first, second])
        self.assertEqual(result.status, "uncertain")
        self.assertEqual(len(assessor.clarification["candidates"]), 2)
        _, single = assess("What are the key points?", [first])
        self.assertEqual(single.status, "insufficient")

    def test_unrelated_and_unsupported_requests_are_not_answered(self):
        _, result = assess("What is the parking allowance?", [self.TRAVEL])
        self.assertEqual(result.status, "insufficient")
        _, result = assess("Summarise the travel policy", [self.TRAVEL])
        self.assertEqual((result.status, result.reason_code), ("uncertain", "unsupported_request"))


class PublicCorpusRemediation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "public-catalog.sqlite"
        cls.catalog = Catalog(cls.db)
        cls.catalog.initialize()
        public_corpus.publish(cls.catalog)
        cls.tokens = {role: cls.catalog.rotate(f"op08-obj05-{role}", role)
                      for role in ("public", "manager", "auditor", "admin")}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def client(self):
        from api.main import app
        self.addCleanup(app.dependency_overrides.clear)
        # The per-minute query rate limit is disabled only so that one class can ask many questions.
        stack = [patch.dict(os.environ, {"GOVERNED_RAG_PROFILE": "operation08"}),
                 patch("enterprise.catalog.DATABASE", self.db), patch("enterprise.runtime.enabled", return_value=False),
                 patch("enterprise.catalog.Catalog.rate", lambda *args, **kwargs: None)]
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
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        answer = "".join(frame.get("content", "") for frame in frames if frame.get("type") == "chunk")
        return frames[-1], answer

    def get(self, client, role, path):
        return client.get(path, headers={"Authorization": "Bearer " + self.tokens[role]})

    def assertTraceable(self, client, role, terminal, answer):
        """Every released line is a verbatim excerpt of a source the same caller may open."""
        bodies = []
        for trace in terminal["retrieval_metadata"]:
            response = self.get(client, role, f"/catalog-citation?chunk_id={trace['chunk_id']}")
            self.assertEqual(response.status_code, 200)
            bodies.append(" ".join(response.json()["body"].split()))
        claims = [line[2:line.rindex(" [Document")] for line in answer.splitlines() if line.startswith("- ")]
        self.assertTrue(claims)
        for claim in claims:
            self.assertTrue(any(" ".join(claim.split()) in body for body in bodies), claim)

    def actor(self, role):
        return self.catalog.authenticate(hash_bytes(self.tokens[role].encode()))

    def test_01_revision_dates_are_provenance_not_effective_dates(self):
        from enterprise.retrieval import ActiveIndex
        view = ActiveIndex(self.catalog, self.actor("admin"))
        extras = [c.metadata.extra for c in view.chunks.values()]
        self.assertEqual(len(extras), 902)
        self.assertTrue(all(e["effective_from"] is None and e["effective_until"] is None for e in extras))
        self.assertTrue(all(e["date_basis"] == "publication_revision" and e["publication_revision"] for e in extras))
        client = self.client()
        rows = self.get(client, "admin", "/catalog").json()["documents"]
        self.assertEqual({row["date_basis"] for row in rows}, {"publication_revision"})
        history = self.get(client, "admin", f"/catalog-history?document_id={rows[0]['document_id']}").json()
        self.assertEqual(history["versions"][0]["date_basis"], "publication_revision")

    def test_02_operator_upload_keeps_stated_effective_date(self):
        copy = Path(self.tmp.name) / "upload.sqlite"
        import sqlite3
        with sqlite3.connect(self.db) as source, sqlite3.connect(copy) as target:
            source.backup(target)
        from enterprise.catalog import Source
        catalog = Catalog(copy)
        admin = catalog.authenticate(hash_bytes(self.tokens["admin"].encode()))
        catalog.mutate(admin, "create", "obj05-upload", source=Source(
            "operator-note.txt", "Operator note", "public", "operator-synthetic", "2026-01-05", None,
            b"# Parking\nStaff parking is allocated by the facilities team."))
        from enterprise.retrieval import ActiveIndex
        view = ActiveIndex(catalog, admin)
        extra = next(c.metadata.extra for c in view.chunks.values() if c.metadata.source_file == "operator-note.txt")
        self.assertEqual((extra["effective_from"], extra["date_basis"], extra["publication_revision"]),
                         ("2026-01-05", "effective", None))

    def test_03_pd13_current_question_receives_no_applicability_determination(self):
        client = self.client()
        terminal, answer = self.ask(client, "manager", "What is the current minimum requirement?")
        self.assertEqual((terminal["decision"], terminal["reason_code"]), ("flag", "assessment_uncertain"))
        self.assertEqual(answer, "")
        self.assertNotIn("100,000", json.dumps(terminal))
        governance = terminal["governance"]
        self.assertEqual(governance["applicability"]["kind"], "temporal_applicability_unestablished")
        terminal, _ = self.ask(client, "manager", "What is the current minimum requirement for grant agreements?")
        self.assertEqual(terminal["decision"], "flag")
        terminal, answer = self.ask(client, "manager", "What is the minimum requirement for grant agreements?")
        self.assertEqual(terminal["decision"], "answer")
        self.assertEqual(terminal["governance"]["applicability"]["kind"], "publication_statement")
        self.assertTraceable(client, "manager", terminal, answer)

    def test_04_repeated_heading_asks_for_clarification_within_role_view(self):
        client = self.client()
        manager, answer = self.ask(client, "manager", "What is the minimum requirement?")
        auditor, _ = self.ask(client, "auditor", "What is the minimum requirement?")
        self.assertEqual((manager["decision"], answer), ("flag", ""))
        named = manager["governance"]["clarification"]["candidates"]
        self.assertEqual(len(named), 9)
        self.assertFalse(any("MR7" in title for title in named))  # legal-class publication is not visible to managers
        self.assertTrue(any("MR7" in title for title in auditor["governance"]["clarification"]["candidates"]))

    def test_05_reassessed_false_refusals_are_answered_from_cited_sources(self):
        client = self.client()
        for role, question, source in (
                ("public", "What is the comply or explain principle?", "grants-general-guidance-s03"),
                ("manager", "What is eligible expenditure?", "grants-mr06-agreements-s07"),
                ("admin", "What is the senior officer responsible for a grant?", "grants-mr01-senior-officer-s05")):
            terminal, answer = self.ask(client, role, question)
            self.assertEqual(terminal["decision"], "answer", (question, terminal))
            self.assertTraceable(client, role, terminal, answer)
            cited = self.get(client, role, f"/catalog-citation?chunk_id={terminal['retrieval_metadata'][0]['chunk_id']}")
            self.assertTrue(cited.json()["filename"].startswith(source), cited.json()["filename"])

    def test_06_fragment_answer_is_replaced_by_whole_sentences(self):
        client = self.client()
        terminal, answer = self.ask(client, "auditor", "What are the risk registers?")
        self.assertEqual(terminal["decision"], "answer")
        first = answer.splitlines()[1]
        self.assertTrue(first.startswith("- Department and ALB risk registers shall include"), first)
        self.assertTraceable(client, "auditor", terminal, answer)

    def test_07_authorization_precedes_heading_location_and_disclosure(self):
        client = self.client()
        terminal, answer = self.ask(client, "manager", "What is the minimum requirement for risk controls?")
        self.assertEqual((terminal["decision"], answer), ("refuse", ""))
        self.assertNotIn("MR7", json.dumps(terminal))
        terminal, answer = self.ask(client, "auditor", "What is the minimum requirement for risk controls?")
        self.assertEqual(terminal["decision"], "answer")
        chunk_id = terminal["retrieval_metadata"][0]["chunk_id"]
        self.assertEqual(self.get(client, "manager", f"/catalog-citation?chunk_id={chunk_id}").status_code, 404)
        terminal, answer = self.ask(client, "public", "What are the responsibilities of the SOR for a grant?")
        self.assertEqual((terminal["decision"], answer), ("refuse", ""))

    def test_08_located_sections_stay_inside_the_role_view(self):
        from enterprise.retrieval import ActiveIndex
        from enterprise.runtime import PublicView, public_assessor
        actor = self.actor("manager")
        view = ActiveIndex(self.catalog, actor)
        store = PublicView(view, public_assessor(view, actor))
        retrieval = store.retrieve("What is the minimum requirement for risk controls?", "manager", 5)
        context = store.evidence_context(retrieval.documents, "manager")
        self.assertTrue(all(view.allowed(view.chunks[d.chunk_id], "manager") for d in context))
        self.assertFalse(any(d.metadata.source_file.startswith("grants-mr07") for d in context))

    def test_09_other_corpora_keep_the_research_assessor(self):
        from enterprise.runtime import public_assessor
        view = SimpleNamespace(manifest={"corpus": "alder-circuit-enterprise-v2"})
        self.assertIsNone(public_assessor(view, self.actor("manager")))


if __name__ == "__main__":
    unittest.main()
