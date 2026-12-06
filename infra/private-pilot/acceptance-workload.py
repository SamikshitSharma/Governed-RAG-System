"""Exercise the synthetic release through the operator tunnel and write redacted receipts."""

import argparse
import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import ssl
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener


CORPUS = "alder-circuit-enterprise-v2.0.0"
OUTCOMES = (
    ("public", "What is the visitor booking lead time?", "answer", "grounded_answer"),
    ("public", "What is the current cash reconciliation threshold?", "refuse", "insufficient_evidence"),
    ("manager", "What is the current loading control threshold?", "flag", "material_conflict"),
)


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
        self.check("approved local synthetic execution", system["profile"] == "operation08" and
                   system["corpus"] == CORPUS and system["configured_inference"] == "local-extractive" and
                   system["verification_backend"] == "local-exact" and system["provider_status"] == "disabled")
        return system["catalog_generation"]

    def catalog(self, role, document):
        return next((item for item in self.request("catalog", role)["documents"]
                     if item["document_id"] == document), None)

    def audit(self, document, expected):
        events = self.request("catalog-audit", "admin")["events"]
        events = [event for event in reversed(events)
                  if event["document_id"] == document and event["result"] == "committed"]
        actual = [(event["action"], event["version_id"]) for event in events]
        self.check("catalog audit matches committed version sequence", actual == expected and
                   all(event["actor"] == "op08-pilot-admin" and event["role"] == "admin" for event in events))

    def run(self, identifier):
        generation = self.profile()
        for role, question, decision, reason in OUTCOMES:
            items = self.request("query", role, payload={"question": question})
            terminal = items[-1]
            self.check(f"released {decision} decision with {reason}", terminal["decision"] == decision and
                       terminal["reason_code"] == reason and
                       any(item["type"] == "chunk" for item in items) == (decision == "answer"))
        self.request("catalog-audit", "public", status=403)
        self.request("catalog", "manager", status=403, payload={"operation": "create"})
        self.check("restricted audit and mutation blocked", True)

        def source(content):
            return {
                "filename": f"op10-{identifier}.txt", "title": "Operation 10 synthetic lifecycle fixture",
                "authority": "public", "scope": "operator-synthetic",
                "content_b64": base64.b64encode(content.encode()).decode(),
            }

        first = self.request("catalog", "admin", payload={"operation": "create", **source("Fixture revision one.")})
        document, original = first["document_id"], first["version_id"]
        self.receipt["document_id"] = document
        self.check("uploaded version is visible to public", self.catalog("public", document)["version_id"] == original)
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
        self.request("catalog", "admin", status=409, payload={
            "operation": "delete", "document_id": document, "version_id": original,
        })
        removed = self.request("catalog", "admin", payload={
            "operation": "delete", "document_id": document, "version_id": classified,
        })
        self.check("deletion records a tombstone", removed["state"] == "deleted" and self.catalog("admin", document) is None)
        self.request(history, "admin", status=404)
        expected = [("create", original), ("replace", replacement), ("reclassify", classified), ("delete", classified)]
        self.audit(document, expected)
        self.check("only successful mutations advance the generation", self.profile() == generation + 4)
        self.receipt.update(committed_versions=expected, generation=generation + 4)

    def recheck(self, earlier):
        require(earlier["passed"] is True and earlier["phase"] == "exercise", "An exercise receipt is required")
        require(earlier["target"] == self.receipt["target"] and earlier["tls"] == self.receipt["tls"],
                "Receipt target differs")
        self.check("catalog generation persists", self.profile() == earlier["generation"])
        document = earlier["document_id"]
        self.check("deleted fixture stays absent", self.catalog("admin", document) is None)
        self.audit(document, [tuple(item) for item in earlier["committed_versions"]])
        self.receipt.update(document_id=document, generation=earlier["generation"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("exercise", "recheck"))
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
