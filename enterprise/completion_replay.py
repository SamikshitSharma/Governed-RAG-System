"""Run the fixed engineering fixture through the authenticated in-process HTTP API."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter

from fastapi.testclient import TestClient
from api.main import app
from enterprise import catalog, hosting
from enterprise.corpus import INTEGRATION_PATH, load, sources
from modern_rag.providers import VERIFY


def accounting(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(
            "SELECT id,provider,model,phase,estimated,charged,input_tokens,output_tokens,result "
            "FROM calls WHERE operation='completion-v1' ORDER BY id")]


def replay(output, live):
    if os.getenv("GOVERNED_RAG_PROFILE") != "operation08" or os.getenv("GOVERNED_RAG_RELEASE"):
        raise RuntimeError("Use the isolated Operation 08 workstation profile.")
    if hosting.enabled() != live:
        raise RuntimeError("Replay mode and time-limited approval differ.")
    ledger = hosting.OP07_RUNTIME / "provider-ledger.sqlite"
    cases = json.loads(INTEGRATION_PATH.read_bytes())["cases"]
    if [(c["id"], hosting.pilot_case(c["role"], c["query"])) for c in cases] != [
        ("L1", "L1"), ("L2", "L2"), ("L3", "L3"), ("L4", None)
    ]:
        raise ValueError("Unexpected engineering fixture.")
    if live and accounting(ledger):
        raise RuntimeError("This allocation already contains reservations. Preserve prior results.")
    evidence = {"started_utc": datetime.now(timezone.utc).isoformat(), "live_authorized": live,
                "fixture_sha256": hashlib.sha256(INTEGRATION_PATH.read_bytes()).hexdigest(), "cases": []}
    source = catalog.DATABASE
    # The scratch catalog inherits the restricted accounting-directory ACL.
    # The sole persistent writer for provider costs remains the canonical ledger.
    with TemporaryDirectory(dir=hosting.OP07_RUNTIME) as temporary:
        target = Path(temporary) / "catalog.sqlite"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original, \
                closing(sqlite3.connect(target)) as copy:
            original.backup(copy)
            if live:
                expected = {
                    (doc, version): (source.raw, source.authority)
                    for doc, version, source, active in sources(*load()) if active
                }
                observed = {
                    (doc, version): (raw, authority)
                    for doc, version, raw, authority in copy.execute(
                        "SELECT d.id,v.id,v.content,v.authority FROM documents d "
                        "JOIN versions v ON v.id=d.current_version WHERE d.deleted=0"
                    )
                }
                if observed != expected:
                    raise RuntimeError("Active catalog differs from the approved synthetic source bytes or classification.")
            copy.execute("DELETE FROM sessions")
            copy.execute("UPDATE principals SET enabled=0")
            copy.execute("DELETE FROM research_principals")
            copy.commit()
        catalog.DATABASE = target
        try:
            with output.open("x", encoding="utf8") as record, TestClient(app) as client:
                for case in cases:
                    # One principal per case: rotation never re-enables or changes research eligibility.
                    subject = "op08-completion-" + case["id"].lower()
                    token = catalog.Catalog().rotate(subject, case["role"], ttl=120,
                                                     research=case["id"] != "L4")
                    headers = {"Authorization": "Bearer " + token, "X-Synthetic-Research": "confirmed"}
                    before = len(accounting(ledger))
                    started = perf_counter()
                    reply = client.post("/query", headers=headers, json={"question": case["query"]})
                    elapsed = round((perf_counter() - started) * 1000, 2)
                    catalog.Catalog().revoke(subject)
                    events = [json.loads(line[5:]) for line in reply.text.splitlines() if line.startswith("data:")]
                    terminal = next((e for e in events if e["type"] in {"complete","refusal","flag"}), {})
                    answer = "".join(e["content"] for e in events if e["type"] == "chunk")
                    gov = terminal.get("governance", {})
                    rows = accounting(ledger)[before:]
                    evidence["cases"].append({
                        "case": case["id"], "role": case["role"], "http": reply.status_code,
                        "decision": terminal.get("decision"), "reason": terminal.get("reason_code"),
                        "verification_backend": gov.get("verification_backend"), "governance": gov,
                        "genuine_hosted_answer": terminal.get("decision") == "answer" and
                            gov.get("verification_backend") == VERIFY and
                            any(r["model"] == VERIFY and r["result"] == "complete" for r in rows),
                        "answer": answer, "expectation": case["decision"], "expected_facts":
                            {fact: fact.casefold() in answer.casefold() for fact in case["expected"]},
                        "wall_ms": elapsed, "ledger": rows,
                    })
                    record.seek(0)
                    json.dump(evidence, record, indent=2)
                    record.truncate()
                    record.flush()
                    os.fsync(record.fileno())
                    if (not live or case["id"] == "L4") and rows:
                        raise RuntimeError("Unexpected accounting activity.")
        finally:
            catalog.DATABASE = source


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--live", action="store_true")
    args = cli.parse_args()
    replay(args.output, args.live)
