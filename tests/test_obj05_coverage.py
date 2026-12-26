"""OBJ05-CLOSURE-03: whole-section completeness accounts for all substantive text in the matched section.

The definition fallback reads from the defining sentence, which may sit after other text in the same section. A
whole-section ``complete`` claim must therefore account for substantive text before, within and after the released
passages, and for a section whose start is not in view. Formatting alone (bare paragraph numbers, rules) is not
content. These are application-integration checks on development cases, not research results.
"""
from __future__ import annotations

import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from enterprise.public_answering import substantive
from test_obj05_final import assess, chunk, publish_copy, reasons

MARIGOLD = "A marigold marker is a paper label used to identify the sample tray."
TITLE = "Workshop note §1 Workshop logistics"


class CoverageInvariant(unittest.TestCase):
    def answer(self, text, question="What is a marigold marker?", documents=None, authorized=None):
        documents = documents or [chunk("note", 0, text, TITLE)]
        assessor, result = assess(question, documents, authorized)
        self.assertEqual(result.status, "sufficient")
        return assessor, [passage.text for passage in result.passages]

    def test_substantive_text_before_a_definition_makes_the_answer_partial(self):
        assessor, passages = self.answer(
            "# Workshop logistics\nBring a notebook and protective glasses to the workshop.\n" + MARIGOLD)
        self.assertEqual(passages, [MARIGOLD])  # the released excerpt is unchanged
        self.assertEqual((assessor.coverage["status"], reasons(assessor)), ("partial", ["preceding_text"]))
        self.assertEqual([source["chunk_id"] for source in assessor.coverage["sources"]], ["note-0"])
        self.assertIn("text before the passage shown", assessor.coverage["omissions"][0]["message"])

    def test_a_definition_that_is_the_whole_section_is_complete(self):
        for text in ("# Workshop logistics\n" + MARIGOLD,
                     "# Workshop logistics\n" + MARIGOLD + "\n# Payments\nPayments follow approved claims.",
                     "# Workshop logistics\n" + MARIGOLD + " It is reused for every workshop session."):
            assessor, passages = self.answer(text)
            self.assertEqual(passages[0], MARIGOLD)
            self.assertEqual((assessor.coverage["status"], assessor.coverage["omissions"]), ("complete", []), text)

    def test_formatting_before_a_definition_is_not_content(self):
        for prefix in ("1.\n", "---\n", "(2)\n", "* * *\n", "|---|---|\n"):
            assessor, passages = self.answer("# Workshop logistics\n" + prefix + MARIGOLD)
            self.assertEqual(passages, [MARIGOLD])
            self.assertEqual(assessor.coverage["status"], "complete", repr(prefix))
        assessor, passages = self.answer("# Workshop logistics\n3. " + MARIGOLD)
        self.assertEqual((passages, assessor.coverage["status"]), ([MARIGOLD], "complete"))

    def test_substantive_text_within_the_section_is_disclosed(self):
        # Skipped before the first released sentence, in a read that starts at the section heading.
        scope = chunk("travel", 0, "# Scope\n(an unbalanced aside about travel.\nThe policy covers all staff travel.",
                      "Travel Policy §2 Scope")
        assessor, passages = self.answer("", question="What is the scope?", documents=[scope])
        self.assertEqual(passages, ["The policy covers all staff travel."])
        self.assertEqual(reasons(assessor), ["unquotable_text"])
        # Unquotable text between the definition and later text.
        assessor, passages = self.answer("# Workshop logistics\n" + MARIGOLD + " It is (yellow.\n"
                                         "Trays are collected every evening.")
        self.assertEqual(passages, [MARIGOLD])
        self.assertEqual(reasons(assessor), ["unquotable_text"])

    def test_substantive_text_after_a_definition_is_disclosed(self):
        after = " ".join(f"Rule number {n} applies to every sample tray." for n in range(1, 5))
        assessor, passages = self.answer("# Workshop logistics\n" + MARIGOLD + " " + after)
        self.assertEqual(len(passages), 3)
        self.assertEqual(reasons(assessor), ["length_bound"])
        assessor, passages = self.answer("# Workshop logistics\n" + MARIGOLD + "\n- trays are numbered;")
        self.assertEqual(passages, [MARIGOLD])
        self.assertEqual(reasons(assessor), ["list_not_released"])

    def test_text_before_and_after_are_both_disclosed(self):
        after = " ".join(f"Rule number {n} applies to every sample tray." for n in range(1, 5))
        assessor, _ = self.answer("# Workshop logistics\nBring a notebook to the workshop.\n" + MARIGOLD + " " + after)
        self.assertEqual(reasons(assessor), ["preceding_text", "length_bound"])

    def test_a_section_whose_start_is_not_in_view_is_never_complete(self):
        head = chunk("note", 0, "# Workshop logistics\nBring a notebook and protective glasses to the workshop.",
                     TITLE)
        tail = chunk("note", 1, MARIGOLD, TITLE)
        assessor, passages = self.answer("", documents=[tail], authorized=[head, tail])
        self.assertEqual(passages, [MARIGOLD])
        self.assertEqual(reasons(assessor), ["section_not_fully_visible"])
        # Contrast: a record's opening text before any heading has a known start.
        preamble = chunk("note", 0, MARIGOLD, TITLE)
        assessor, _ = self.answer("", documents=[preamble], authorized=[preamble])
        self.assertEqual(assessor.coverage["status"], "complete")

    def test_substantive(self):
        for line in ("Bring a notebook.", "- trays;", "9. Text follows.", "Table 2", "a"):
            self.assertTrue(substantive(line), line)
        for line in ("9.", "(3)", "---", "* * *", "|---|---|", "  ", "1) 2)"):
            self.assertFalse(substantive(line), line)


class CoverageEndToEnd(unittest.TestCase):
    """The independently reported counterexamples and the existing controls, through the real API."""
    ROLES = ("public", "employee", "engineering", "manager", "admin")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.catalog = publish_copy(Path(self.tmp.name))
        self.tokens = {role: self.catalog.rotate(f"op08-obj05c-{role}", role) for role in self.ROLES}
        from api.main import app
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
        import json
        response = self.client.post("/query", json={"question": question}, headers=self.headers(role))
        self.assertEqual(response.status_code, 200, response.text)
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        return frames[-1], "".join(f.get("content", "") for f in frames if f.get("type") == "chunk")

    def assert_partial_before(self, role, question, sentence):
        terminal, answer = self.ask(role, question)
        self.assertEqual(terminal["decision"], "answer")
        self.assertEqual(answer, f"Based on the retrieved evidence:\n- {sentence} [Document 1]")
        scope = terminal["governance"]["completeness"]
        self.assertEqual(scope["status"], "partial")
        self.assertEqual([o["reason"] for o in scope["omissions"]], ["preceding_text"])
        self.assertTrue(scope["sources"])
        for source in scope["sources"]:  # the omitted text is readable in full under the same role
            self.assertEqual(self.client.get("/catalog-citation", headers=self.headers(role),
                                             params={"chunk_id": source["chunk_id"]}).status_code, 200)
        return scope

    def test_reported_counterexamples_are_partial(self):
        self.assert_partial_before("engineering", "What is metadata?",
                                   "Metadata is information about the characteristics of the data, and how the data "
                                   "should be handled.")
        self.assert_partial_before("employee", "What are analytical tools?",
                                   "Analytical tools are models or methods that are used to produce calculations "
                                   "(especially repetitive or lengthy ones) in a consistent and efficient manner when "
                                   "following guidance and methods.")
        body = (b"# Workshop logistics\nBring a notebook and protective glasses to the workshop.\n"
                + MARIGOLD.encode())
        created = self.client.post("/catalog", headers=self.headers("admin"), json={
            "operation": "create", "filename": "workshop-note.txt", "title": "Workshop note", "authority": "public",
            "scope": "operator", "effective": "2026-01-01", "content_b64": base64.b64encode(body).decode()})
        self.assertEqual(created.status_code, 200, created.text)
        self.assert_partial_before("public", "What is a marigold marker?", MARIGOLD)

    def test_existing_controls_are_unchanged(self):
        for question in ("What are the ineligible expenditure categories?",
                         "What is the minimum requirement for grant agreements?"):
            terminal, _ = self.ask("manager", question)
            scope = terminal["governance"]["completeness"]
            self.assertEqual((terminal["decision"], scope["status"], scope["omissions"]), ("answer", "complete", []))
        for question in ("What are the responsibilities of the senior officer responsible for a grant?",
                         "What are the responsibilities of the SOR for a grant?"):
            terminal, _ = self.ask("manager", question)
            scope = terminal["governance"]["completeness"]
            self.assertEqual([o["reason"] for o in scope["omissions"]], ["list_exceeds_bounds", "section_continues"])


if __name__ == "__main__":
    unittest.main()
