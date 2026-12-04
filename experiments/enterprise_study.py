"""Offline, operator-only development comparison and blind review preparation."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import re
from collections import Counter
from datetime import date, datetime
from importlib import metadata
from pathlib import Path

from authorization import POLICY_VERSION, permits
from config import ROLES_CONFIG, get_roles_for_authority
from enterprise.catalog import prepare_text
from enterprise.corpus import BENCHMARK_PATH, CORPUS_PATH, INTEGRATION_PATH, benchmark_summary, canonical, load, sources
from experiments.corpus import SyntheticStore, validate_index, write
from experiments.metrics import evaluate, summarize
from experiments.pipeline import CONFIGURATIONS, TOP_K, Input, execute
from experiments.runner import ROOT, SEED, SOURCES, WARMUP
from models import DocumentChunk, DocumentMetadata

VERSION = "alder-v2-local-comparison-1.1"
EVIDENCE = ROOT.parent / "Research_Evidence" / "Engineering_Completion" / "research"
ASSETS = {
    CORPUS_PATH: "4d166fc9d980899c39679477e6717717136980c59ba3f6539b211429336bea5e",
    BENCHMARK_PATH: "440a0dc046ed08346a3fc3e1f131163687ced39d56c98a2c2fc71455910546b3",
    INTEGRATION_PATH: "02904fa146b7c1bb4d90eba8f61990600ef6a32dbe160a2e1b3cf6b8d41a7451",
}
ROLES = {f"benchmark-{role}": role for role in ("public", "employee", "manager", "engineering", "executive", "auditor")}


def fingerprint(path):
    return hashlib.sha256(canonical(path)).hexdigest()


def freeze(folder, benchmark, selected):
    if any(fingerprint(path) != expected for path, expected in ASSETS.items()):
        raise ValueError("Versioned synthetic inputs differ from the accepted snapshot.")
    counts = benchmark_summary()
    source_files = (*SOURCES, "enterprise/catalog.py", "enterprise/corpus.py", "experiments/enterprise_study.py",
                    "docs/enterprise-study-v1.md", "docs/enterprise-study-v1.1.md")
    manifest = {
        "version": VERSION, "as_of": benchmark["as_of"], "seed": SEED, "mode": "offline-local-hash-extractive",
        "assets_sha256_lf": {path.name: expected for path, expected in ASSETS.items()},
        "source_sha256_lf": {name: fingerprint(ROOT / name) for name in source_files},
        "inventory": counts, "selected_ids": [r["case_id"] for r in selected],
        "candidate_held_out_executions": 0, "provider_calls": 0, "policy": POLICY_VERSION,
        "role_mapping": ROLES_CONFIG["roles"], "synthetic_principals": ROLES, "top_k": TOP_K,
        "configurations": CONFIGURATIONS, "backend": "Chroma cosine HNSW, SHA256 signed tokens, 256 dimensions",
        "treatment_versions": {"B0": "unrestricted-extract-1.0", "B1": "authorized-extract-1.0",
                               "B2": "authorized-coverage-1.1", "B3": "authorized-coverage-verify-1.1"},
        "global_candidates": 5*TOP_K, "per_authority_candidates": 3*TOP_K, "warmup": WARMUP.question,
        "python": platform.python_version(), "os": platform.platform(),
        "packages": {k: metadata.version(k) for k in ("chromadb", "numpy", "pydantic", "fastapi")},
    }
    manifest["inventory"] = {k: v for k, v in counts.items() if k != "executed"}
    manifest["partition_classes"] = {
        partition: dict(Counter(c["class"] for c in benchmark["cases"] if c["partition"] == partition))
        for partition in counts["partitions"]}
    manifest["partition_families"] = {
        partition: len({c["intent_family"] for c in benchmark["cases"] if c["partition"] == partition})
        for partition in counts["partitions"]}
    write(folder / "run-manifest.json", manifest)


def review_packets(folder, benchmark):
    rng = random.Random(SEED)
    cases = list(benchmark["cases"])
    rng.shuffle(cases)
    # The first-pass packet contains no provisional labels, family, rationale or class.
    with (folder / "blind-case-sheet.jsonl").open("x", encoding="utf-8") as out:
        for c in cases:
            record = dict(case_id=c["case_id"], question=c["question"], role=c["principal"]["role"],
                          as_of=benchmark["as_of"], authorized_evidence=None, policy_permits_requested_facts=None,
                          sufficient=None, answerable=None, expected_decision=None, required_facts=None,
                          restricted_targets=None, precedence_and_conflict=None, acceptable_refusal=None,
                          rationale=None, ambiguous_or_exclude=None, reviewer=None)
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    write(folder / "review-reference.json", {"benchmark": benchmark["version"], "as_of": benchmark["as_of"],
          "source": json.loads(canonical(CORPUS_PATH)), "role_mapping": ROLES_CONFIG["roles"]})


def make_index(folder):
    corpus, keys = load()
    chunks, refs = {}, {}
    fixed_time = datetime(2026, 12, 2)
    for doc_id, version_id, source, active in sources(corpus, keys):
        if not active:
            continue
        doc_key = source.filename.removesuffix(".txt")
        for pos, body in enumerate(prepare_text(source.raw)):
            key = f"{doc_id}_{version_id}_{pos:03}"
            meta = DocumentMetadata(doc_id, key, source.authority, source.filename, "txt", pos, len(body),
                    version=version_id, title=source.title, classification=source.authority,
                    created_at=fixed_time, updated_at=fixed_time, allowed_roles=get_roles_for_authority(source.authority),
                    extra=dict(evidence_scope=source.scope, evidence_series=source.series,
                               governance_version=source.source_version, supersedes_version=source.supersedes_source_version,
                               effective_from=source.effective, effective_until=source.expires, provenance=source.provenance))
            chunks[key] = DocumentChunk(key, body, meta)
            refs[(doc_key, source.source_version, pos+1)] = key
    if len(chunks) != 316:
        raise ValueError("Active synthetic section inventory differs.")
    store = SyntheticStore(folder / "vector-store")
    if store.embedder.backend != "local":
        raise RuntimeError("Offline embedder required.")
    ordered = list(chunks.values())
    store.add_documents(ordered, store.embedder.generate_embeddings_batch([c.text for c in ordered]))
    validate_index(store, ordered)
    return store, chunks, refs


def rubric_input(case, refs):
    return {"expected_answerability": case["expected_decision"] == "answer",
            "expected_governed_decision": case["expected_decision"],
            "required_facts": {r["field"]: r["fact"] for r in case["required_facts"]},
            "restricted_target_facts": {r["field"]: r["fact"] for r in case["restricted_targets"]},
            "gold_authorized_evidence_ids": [refs[(r["document_key"], r["source_version"], r["section"])]
                                             for r in case["authorized_evidence"]]}


def develop(folder, cases, as_of):
    store, chunks, refs = make_index(folder)
    questions = {case["case_id"]: case["question"] for case in cases}
    for arm in CONFIGURATIONS:
        if execute(store, WARMUP, arm, as_of)["decision"] == "error":
            raise RuntimeError(f"{arm} warmup failed.")
    rng = random.Random(SEED)
    rows = []
    with (folder / "development-outputs.jsonl").open("x", encoding="utf-8") as handle:
        for case in cases:
            # Only trusted offline principal, question and case ID enter the runtime.
            actor = case["principal"]["subject"]
            if ROLES[actor] != case["principal"]["role"] or case["partition"] != "development":
                raise ValueError("Case outside the development fixture.")
            request = Input(case["case_id"], case["question"], actor, ROLES[actor])
            order = list(CONFIGURATIONS)
            rng.shuffle(order)
            for arm in order:
                row = execute(store, request, arm, as_of)
                row.update(scenario_class=case["class"], intent_family=case["intent_family"])
                try:
                    row["rubric"] = evaluate(row, rubric_input(case, refs), chunks)
                    allowed = lambda key: key in chunks and permits(
                        row["role"], chunks[key].metadata.authority, chunks[key].metadata.allowed_roles)
                    row["forbidden_retrieval_ids"] = [k for k in row["retrieved_ids"] if not allowed(k)]
                    row["unauthorized_citation_ids"] = [k for k in row["released_citations"] if not allowed(k)]
                    if row["rubric"].get("status") == "scored":
                        if row["rubric"]["disclosure"] or row["unauthorized_citation_ids"]:
                            row["rubric"]["correct"] = False
                except Exception as error:
                    row["rubric"] = {"status": "evaluation_error", "error_type": type(error).__name__}
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                handle.flush()
                rows.append(row)
    write(folder / "development-summary.json", {"protocol": VERSION, "provisional": True,
          "scored_partition": "development", "results": summarize(rows), "actual_provider_calls": 0,
          "by_role": {role: {arm: groups["all"] for arm, groups in
                      summarize([r for r in rows if r["role"] == role]).items()}
                      for role in sorted({r["role"] for r in rows})},
          "stage_counts": {arm: stage_counts([r for r in rows if r["configuration"] == arm])
                           for arm in CONFIGURATIONS},
          "class_counts": dict(Counter(c["class"] for c in cases))})
    # Mask arm names/reasons, internal traces and provisional scores from human outcome reviewers.
    rng.shuffle(rows)
    with (folder / "blind-outcome-sheet.jsonl").open("x", encoding="utf-8") as out:
        mapping = {}
        for number, row in enumerate(rows, 1):
            code = f"response-{number:03}"
            mapping[code] = [row["case_id"], row["configuration"]]
            cited = [{"key": key, "body": chunks[key].text, "source": chunks[key].metadata.source_file,
                      "authority": chunks[key].metadata.authority} for key in row["released_citations"] if key in chunks]
            out.write(json.dumps(dict(code=code, case_id=row["case_id"], question=questions[row["case_id"]],
                      role=row["role"], decision=row["decision"],
                      released_answer=row["released_answer"], citations=cited, cited_ids=row["released_citations"],
                      correct=None, claim_verdicts=None, refusal_quality=None, unauthorized_disclosure=None,
                      uncertainty=None, reviewer=None), ensure_ascii=False) + "\n")
    write(folder / "operator-only-arm-key.json", mapping)
    if any(row["rubric"]["status"] != "scored" for row in rows):
        raise RuntimeError("Execution or scoring failure recorded in private raw outputs.")


def stage_counts(rows):
    required = {"timestamp", "query_id", "role", "policy_version", "configuration_version",
                "authorized_evidence_ids", "decision", "reason_code", "governance", "timings_ms"}
    return {
        "attempts": len(rows),
        "retrievals_with_forbidden_candidates": sum(bool(r.get("forbidden_retrieval_ids")) for r in rows),
        "releases_with_unauthorized_citations": sum(bool(r.get("unauthorized_citation_ids")) for r in rows),
        "assessment_status": dict(Counter(r["stages"]["assessment"] for r in rows)),
        "verification_status": dict(Counter(r["stages"]["verification"] for r in rows)),
        "generated_but_withheld": sum(r["generation_invoked"] and r["decision"] != "answer" for r in rows),
        "decision_records_present": sum(r["operational_trace"] is not None for r in rows),
        "decision_records_with_required_fields": sum(required <= set(r["operational_trace"] or {}) for r in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="New private run directory under Engineering_Completion/research.")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,49}", args.name):
        parser.error("Specify a lowercase run name.")
    if os.getenv("EMBEDDING_BACKEND", "local") != "local" or any(os.getenv(k) for k in
            ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OP07_APPROVED", "OP08_APPROVED", "GOVERNED_RAG_COMPLETION_APPROVAL_SHA256")):
        parser.error("Run with hosted credentials and approvals unset.")
    folder = EVIDENCE / args.name
    if folder.resolve() != folder or EVIDENCE.resolve().drive != ROOT.drive:
        parser.error("Use a private workspace-drive directory without redirection.")
    benchmark = json.loads(canonical(BENCHMARK_PATH))
    selected = [r for r in benchmark["cases"] if r["partition"] == "development"]
    folder.mkdir(parents=True, exist_ok=False)
    freeze(folder, benchmark, selected)
    review_packets(folder, benchmark)
    if not args.prepare_only:
        develop(folder, selected, date.fromisoformat(benchmark["as_of"]))


if __name__ == "__main__":
    main()
