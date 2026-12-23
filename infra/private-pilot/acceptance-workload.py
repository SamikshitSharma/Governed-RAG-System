"""Exercise the release through the operator tunnel and write redacted receipts."""

import argparse
import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import ssl
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener


CORPORA = {
    "synthetic": ("alder-circuit-enterprise-v2.0.0", (
        ("public", "What is the visitor booking lead time?", "answer", "grounded_answer"),
        ("public", "What is the current cash reconciliation threshold?", "refuse", "insufficient_evidence"),
        ("manager", "What is the current loading control threshold?", "flag", "material_conflict"),
    )),
    # The second and third questions have the same words: only the server-assigned role differs.
    "public": ("ukgov-functional-standards-public-v1", (
        ("public", "What are functional standards?", "answer", "grounded_answer"),
        ("public", "What are the responsibilities of the SOR for a grant?", "refuse", "insufficient_evidence"),
        ("manager", "What are the responsibilities of the SOR for a grant?", "answer", "grounded_answer"),
        ("manager", "What is the minimum requirement?", "flag", "assessment_uncertain"),
    )),
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def require(condition, check):
    if not condition:
        raise ValueError(check)


class Pilot:
    def __init__(self, args):
        if args.local_rehearsal and args.ca is None:
            self.url = "http://127.0.0.1:3010"
            self.http = build_opener(ProxyHandler({}), NoRedirect())
        else:
            require(args.ca is not None, "The tunnel requires its verified TLS trust file")
            self.url = "https://127.0.0.1:3030"
            tls = ssl.create_default_context(cafile=str(args.ca))
            self.http = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=tls))
        self.corpus, self.outcomes = CORPORA[args.corpus]
        self.tokens = {}
        for role in ("public", "manager", "admin"):
            token = (args.credentials / (role + ".token")).read_text(encoding="ascii").strip()
            require(token and token.isascii() and not any(char.isspace() for char in token), "Invalid fixture credential")
            self.tokens[role] = token
        self.receipt = {
            "schema": 1,
            "target": "local-rehearsal" if args.local_rehearsal else "private-ssh-tunnel",
            "tls": args.ca is not None,
            "phase": args.phase,
            "corpus": self.corpus,
            "started_utc": datetime.now(timezone.utc).isoformat(),
            "checks": [],
        }

    def check(self, name, condition):
        require(condition, name)
        self.receipt["checks"].append(name)

    def request(self, path, role=None, *, payload=None, status=200):
        headers = {"Accept": "application/json, text/event-stream"}
        if role:
            headers["Authorization"] = "Bearer " + self.tokens[role]
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(self.url + "/api/" + path, data=data, headers=headers)
        try:
            with self.http.open(request, timeout=20) as response:
                require(response.status == status, "Unexpected status for " + path)
                body = response.read(2_000_001)
                require(len(body) <= 2_000_000, "Response exceeds fixture bound")
                if response.headers.get_content_type() == "text/event-stream":
                    return [json.loads(line[6:]) for line in body.decode().splitlines() if line.startswith("data: ")]
                return json.loads(body)
        except HTTPError as error:
            with error:
                require(error.code == status, f"{path} returned {error.code}, expected {status}")
        except URLError:
            raise ValueError("Private endpoint transport failed") from None

    def profile(self):
        self.request("session", status=401)
        self.check("anonymous session rejected", True)
        for role in self.tokens:
            identity = self.request("session", role)
            self.check(f"verified {role} fixture role", identity["role"] == role and
                       identity["subject"] == "op08-pilot-" + role)
        system = self.request("system", "admin")
        self.check("expected corpus with local execution", system["profile"] == "operation08" and
                   system["corpus"] == self.corpus and system["configured_inference"] == "local-extractive" and
                   system["verification_backend"] == "local-exact" and system["provider_status"] == "disabled")
        return system["catalog_generation"]

    def public_records(self):
        """The authentic corpus keeps its attribution, licence, revision dates and simulated access classes."""
        records = self.request("catalog", "admin")["documents"]
        self.check("192 public records are active", len(records) == 192)
        self.check("every record names its GOV.UK source, licence and simulated class", all(
            row["provenance"].startswith("Authentic public source: UK Government (GOV.UK") and
            "Open Government Licence v3.0; https://www.gov.uk/" in row["provenance"] and
            row["provenance"].endswith(f"simulated access class '{row['authority']}'") for row in records))
        self.check("every date is a publication revision", all(row["date_basis"] == "publication_revision" for row in records))
        visible = self.request("catalog", "public")["documents"]
        self.check("the public role sees only its class", 0 < len(visible) < len(records) and
                   {row["authority"] for row in visible} == {"public"})
        self.request("research-summary", "admin", status=503)
        self.check("synthetic research results are not shown", True)

    def catalog(self, role, document):
        return next((item for item in self.request("catalog", role)["documents"]
                     if item["document_id"] == document), None)

    def audit(self, document, expected):
        """The change log of an active document. Returns the sequence number of each committed event."""
        events = [event for event in reversed(self.request("catalog-audit", "admin")["events"])
                  if event["document_id"] == document and event["result"] == "committed"]
        self.check("catalog audit matches committed version sequence",
                   [(event["action"], event["version_id"]) for event in events] == expected and
                   all(event["actor"] == "op08-pilot-admin" and event["role"] == "admin" and
                       not event["restricted_details"] for event in events))
        return [event["seq"] for event in events]

    def audit_after_deletion(self, document, committed):
        """The same events, plus the deletion, still show who did what, but nothing about the document."""
        response = self.request("catalog-audit", "admin")["events"]
        events = [event for event in reversed(response) if event["seq"] in [seq for seq, _, _ in committed]]
        self.check("catalog audit keeps the actions of a deleted document without its details",
                   [(event["seq"], event["action"]) for event in events] == [(seq, action) for seq, action, _ in committed] and
                   all(event["actor"] == "op08-pilot-admin" and event["result"] == "committed" and
                       event["restricted_details"] for event in events) and
                   not any(value in json.dumps(response) for value in (document, *(version for _, _, version in committed))))

    def decisions(self, expected):
        """Every released decision has a durable record, which only the audit roles can read."""
        records = {record["query_id"]: record for record in self.request("decision-audit", "admin")["decisions"]
                   if record["event"] == "decided"}
        self.check("each decision is recorded for its actor", all(
            query in records and [records[query][key] for key in ("role", "decision", "reason_code")] == rest and
            records[query]["actor"] == "op08-pilot-" + rest[0] and
            bool(records[query]["evidence"] or records[query]["restricted_evidence"]) == (rest[1] == "answer")
            for query, *rest in expected))

    def named_evidence(self, query):
        """The evidence of one decision record as Admin sees it: the IDs named, and how many more are only counted."""
        record = next(item for item in self.request("decision-audit", "admin")["decisions"] if item["query_id"] == query)
        return record["evidence"], record["restricted_evidence"]

    def run(self, identifier):
        generation = self.profile()
        if self.corpus == CORPORA["public"][0]:
            self.public_records()
        released = []
        for role, question, decision, reason in self.outcomes:
            items = self.request("query", role, payload={"question": question})
            terminal = items[-1]
            self.check(f"released {decision} decision with {reason}", terminal["decision"] == decision and
                       terminal["reason_code"] == reason and
                       any(item["type"] == "chunk" for item in items) == (decision == "answer"))
            released.append([terminal["query_id"], role, decision, reason])
        self.decisions(released)
        self.receipt["decisions"] = released
        for role in ("public", "manager"):
            self.request("decision-audit", role, status=403)
        self.request("catalog-audit", "public", status=403)
        self.request("catalog", "manager", status=403, payload={"operation": "create"})
        self.check("restricted audit and mutation blocked", True)

        def source(content):
            return {
                "filename": f"op10-{identifier}.txt", "title": "Operation 10 synthetic lifecycle fixture",
                "authority": "public", "scope": "operator-synthetic",
                "content_b64": base64.b64encode(content.encode()).decode(),
            }

        first = self.request("catalog", "admin", payload={"operation": "create", **source(
            "# Fixture Review Interval\n\nThe fixture review interval is 41 days.")})
        document, original = first["document_id"], first["version_id"]
        self.receipt["document_id"] = document
        self.check("uploaded version is visible to public", self.catalog("public", document)["version_id"] == original)
        terminal = self.request("query", "public", payload={"question": "What is the fixture review interval?"})[-1]
        self.check("the uploaded document answers a question", terminal["decision"] == "answer")
        released.append([terminal["query_id"], "public", "answer", terminal["reason_code"]])
        cited, hidden = self.named_evidence(terminal["query_id"])
        self.check("its decision record names the uploaded version", bool(cited) and not hidden and
                   all(chunk.startswith(f"{document}_{original}_") for chunk in cited))
        history = "catalog-history?document_id=" + document
        old_citation = f"catalog-citation?chunk_id={document}_{original}_000"
        replacement = self.request("catalog", "admin", payload={
            "operation": "replace", "document_id": document, "version_id": original, **source("Fixture revision two."),
        })["version_id"]
        self.request(old_citation, "admin", status=404)
        active = self.catalog("public", document)
        self.check("replacement has a new ID and original predecessor", active["version_id"] == replacement and
                   active["predecessor"] == original)
        classified = self.request("catalog", "admin", payload={
            "operation": "reclassify", "document_id": document, "version_id": replacement, "authority": "financial",
        })["version_id"]
        self.check("reclassification removes public visibility", self.catalog("public", document) is None)
        self.request(history, "public", status=403)
        versions = self.request(history, "admin")["versions"]
        self.check("history retains two retired versions and one active version",
                   {item["version_id"]: item["state"] for item in versions} ==
                   {original: "retired", replacement: "retired", classified: "active"})
        expected = [("create", original), ("replace", replacement), ("reclassify", classified)]
        events = self.audit(document, expected)
        self.request("catalog", "admin", status=409, payload={
            "operation": "delete", "document_id": document, "version_id": original,
        })
        removed = self.request("catalog", "admin", payload={
            "operation": "delete", "document_id": document, "version_id": classified,
        })
        self.check("deletion records a tombstone", removed["state"] == "deleted" and self.catalog("admin", document) is None)
        self.request(history, "admin", status=404)
        self.check("evidence from the deleted document is only counted",
                   self.named_evidence(terminal["query_id"]) == ([], len(cited)))
        committed = [(seq, *event) for seq, event in zip(events, expected)]
        committed.append((self.request("catalog-audit", "admin")["events"][0]["seq"], "delete", classified))
        self.audit_after_deletion(document, committed)
        self.check("only successful mutations advance the generation", self.profile() == generation + 4)
        self.receipt.update(committed_events=committed, generation=generation + 4)

    def recheck(self, earlier):
        require(earlier["passed"] is True and earlier["phase"] == "exercise", "An exercise receipt is required")
        require(all(earlier[key] == self.receipt[key] for key in ("target", "tls", "corpus")),
                "Receipt target differs")
        self.check("catalog generation persists", self.profile() == earlier["generation"])
        document = earlier["document_id"]
        self.check("deleted fixture stays absent", self.catalog("admin", document) is None)
        self.audit_after_deletion(document, [tuple(item) for item in earlier["committed_events"]])
        self.decisions(earlier["decisions"])
        self.receipt.update(document_id=document, generation=earlier["generation"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("exercise", "recheck"))
    parser.add_argument("--corpus", choices=tuple(CORPORA), default="synthetic", help="Corpus this release must serve")
    parser.add_argument("--credentials", type=Path, required=True, help="Protected directory containing fixture tokens")
    parser.add_argument("--ca", type=Path, help="Verified public trust material for the tunnel")
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--earlier-receipt", type=Path)
    parser.add_argument("--local-rehearsal", action="store_true")
    args = parser.parse_args()
    if (args.phase == "recheck") != (args.earlier_receipt is not None):
        parser.error("--earlier-receipt is required only for recheck")
    pilot = Pilot(args)
    with args.receipt.open("x", encoding="utf-8") as receipt:
        passed = False
        try:
            if args.phase == "exercise":
                pilot.run(uuid.uuid4().hex[:12])
            else:
                pilot.recheck(json.loads(args.earlier_receipt.read_text(encoding="utf-8")))
            passed = True
        finally:
            pilot.receipt.update(passed=passed, finished_utc=datetime.now(timezone.utc).isoformat())
            json.dump(pilot.receipt, receipt, indent=2)
            receipt.write("\n")


if __name__ == "__main__":
    main()
