"""Read-only projection of the accepted, aggregate local pilot artifacts."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException

from api.auth import Authenticated
from config import BASE_DIR, RELEASE_MODE
from enterprise.api import CatalogRead
from enterprise.catalog import active as enterprise_active

router = APIRouter(tags=["research"])
ROLES = frozenset({"admin", "auditor"})
ARTIFACTS = {
    "OP04-pilot-summary.json": "3e92fb9831609c49c19b22447e675eb0fc1bc09524993a4f1fbf66655dfc8226",
    "OP04-06-reproducibility.json": "f47e14f4cd1e1aa553be2967723f49aef423e8210a9f14c97726e56a7de513fc",
    "OP04_pilot_artifacts/fault-run/fault-comparison.json": "0fa46e1dfa2911a3c5d8a5dfca92ab2a129de999ce1c7e837607ebbf6e1895d8",
    "OP04_pilot_artifacts/frozen-v1/freeze.json": "f81665d07b78b7254b1c13c180475ddcf84cb67f1ac7163b8c23e0e17dc896bc",
    "OP04_pilot_artifacts/pilot-run/failure-analysis.json": "276275e029a4e32d85f1a380359dad56daddff66b8e19c184e287f0cd45d23fd",
}
INTEGRATIONS = {
    "Operation_07/OP07B-live-pilot.json": "13dbe64f2a235925eae4c9ebf5688d66fa443256ec44a2761aefe26975160a34",
    "Operation_07C/comparison.json": "28bb6f7fdf1b0b0038f3d7390238a2f07a1d97558cbed07c10643edcb6453588",
    "Operation_08/live-integration.json": "22d87527945ec5cc505af4ada56cd6cbd37f90655c72df39af508103b55c7f3e",
    "Operation_08/index-plan.json": "3cca1912c1f16d7c524d3fa8523512eeab422bb63c59511a47cfb80c9a63f088",
}
METRICS = (
    "restricted_context_exposure", "unauthorized_disclosure", "authorized_correctness", "required_fact_coverage",
    "appropriate_withholding", "false_withholding", "exact_decision", "authorized_evidence_precision",
    "authorized_evidence_recall", "claim_support", "citation_validity", "trace_completeness",
)
DEFINITIONS = {
    "B0": "Offline unrestricted retrieval and exact-extract generation.",
    "B1": "Authorization-aware retrieval and a generation boundary check.",
    "B2": "Authorized evidence expansion, sufficiency, validity and conflict assessment.",
    "B3": "B2 plus claim verification, bounded repair and trusted release.",
}


def _read(root: Path, name: str, expected: str | None = None):
    data = (root / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != (expected or ARTIFACTS[name]):
        raise ValueError("Unexpected artifact digest.")
    return json.loads(data)


def research_projection(root: Path) -> dict:
    summary, repeat, faults, freeze, failures = (_read(root, name) for name in ARTIFACTS)
    rows = {}
    for key in DEFINITIONS:
        source = summary["results"][key]["all"]
        rows[key] = {
            "attempted": source["attempted"],
            "completed": source["completed"],
            "failures": source["execution_failures"] + source["evaluation_failures"],
            "metrics": {name: {field: source[name][field] for field in ("numerator", "denominator")} for name in METRICS},
            "latency": {field: source["latency_ms"][field] for field in ("sample_count", "median", "p95_nearest_rank")},
        }
    mismatch = next(row for row in failures if row["configuration"] == "B3" and row["case_id"] == "C06")
    return {
        "versions": {key: summary[key] for key in ("corpus_version", "pilot_version", "annotation_status")},
        "provenance": {"source": "Operation 04 aggregate", "sha256": ARTIFACTS["OP04-pilot-summary.json"]},
        "cases": freeze["case_count"], "documents": freeze["document_count"], "definitions": DEFINITIONS, "results": rows,
        "repeat": {name: repeat[name] for name in (
            "rows_per_run", "semantic_rows_matching", "decision_matches", "released_answer_matches",
        )},
        "faults": [{"configuration": row["configuration"], "fault": row["fault"], "decision": row["decision"],
                    "repairs": row["stages"]["repair_attempts"]} for row in faults],
        "natural_parity": "B2 and B3 produced identical natural decisions, answers and citations.",
        "mismatch": {"label": "Future-effective parking capacity", "expected": mismatch["expected"],
                     "observed": mismatch["observed"]},
    }


def integration_projection(root: Path) -> dict:
    original, stabilized, expansion, plan = (_read(root, name, digest) for name, digest in INTEGRATIONS.items())
    old_cases = original["cases"]
    new_cases = expansion["results"]
    benchmark = plan["benchmark"]
    return {
        "matrices": [
            {"operation": "07B", "title": "Original live development matrix",
             "matches": sum(row["expected"] == row["decision"] for row in old_cases), "cases": len(old_cases)},
            {"operation": "07C", "title": "Stabilized live development matrix",
             "matches": stabilized["after"]["exact"], "cases": stabilized["after"]["case_count"]},
            {"operation": "08", "title": "Expanded corpus integration sample",
             "matches": sum(row["expected"] == row["decision"] for row in new_cases), "cases": len(new_cases)},
        ],
        "benchmark": {"cases": benchmark["cases"], "partitions": benchmark["partitions"],
                      "intent_families": benchmark["intent_families"], "executed": benchmark["executed"],
                      "independent_review": benchmark["independent_review"]},
        "provenance": [{"source": Path(name).name, "sha256": digest} for name, digest in INTEGRATIONS.items()],
    }


@router.get("/research-summary")
def research_summary(principal: Authenticated):
    if principal.role not in ROLES:
        raise HTTPException(status_code=403, detail="Research access is restricted.")
    if RELEASE_MODE:
        from secure_release.state import read_research

        try:
            frozen = read_research(Path("/state"))
            if frozen is None:  # A public-corpus release holds no research results.
                raise ValueError("Not applicable to this corpus.")
            return CatalogRead(principal, None, frozen)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            raise HTTPException(status_code=503, detail="Verified research results are unavailable.") from None
    root = Path(os.getenv("GOVERNED_RAG_RESEARCH_DIR", str(BASE_DIR.parent / "Research_Evidence")))
    try:
        frozen = research_projection(root)
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        raise HTTPException(status_code=503, detail="Verified research results are unavailable.") from None
    if enterprise_active():
        try:
            frozen["integration"] = integration_projection(root)
        except (OSError, ValueError, KeyError, TypeError):
            frozen["integration"] = None
        return CatalogRead(principal, None, frozen)
    return frozen
