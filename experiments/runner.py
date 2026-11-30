"""Freeze, execute and report the local synthetic experiment by CLI."""
from __future__ import annotations

import argparse
import json
import os
import platform
import random
import re
from datetime import date
from importlib import metadata
from pathlib import Path

from authorization import POLICY_VERSION
from config import ROLES_CONFIG
from experiments.corpus import DATA, PRINCIPALS, build_index, corpus_chunks, digest, read, validate_labels, write
from experiments.metrics import evaluate, summarize
from experiments.pipeline import CONFIGURATIONS, TOP_K, Input, execute

ROOT = DATA.parents[1]
SEED = 417
VERSION = "alder-circuit-harness-v1.0.0"
ASSETS = ("corpus-v1.json", "pilot-v1.json", "demo-v1.json")
SOURCES = (
    "audit_logger.py", "authorization.py", "config.py", "query.py", "models.py", "embeddings.py", "vector_store.py",
    "answer_generator.py", "faithfulness_checker.py", "evidence_governance.py", "claim_verification.py",
    "experiments/corpus.py", "experiments/pipeline.py", "experiments/metrics.py", "experiments/runner.py",
)
WARMUP = Input("W01", "What is the service on-call owner?", "pilot-engineering", "engineering")


def policy() -> dict:
    return {"version": POLICY_VERSION, "mapping": ROLES_CONFIG, "principals": PRINCIPALS}


def lock(folder: Path) -> dict:
    return read(folder / "freeze.json")


def freeze(folder: Path) -> None:
    corpus, benchmark, demo = (read(DATA / name) for name in ASSETS)
    chunks = corpus_chunks(corpus)
    validate_labels(benchmark, chunks)
    seen = {case["question"] for case in benchmark["cases"]}
    if seen.intersection([*(row["question"] for row in demo["cases"]), *demo["development_questions"]]):
        raise ValueError("Demonstration/development questions overlap the frozen pilot.")
    name = folder / "frozen-v1"
    name.mkdir()
    for item in ASSETS:
        (name / item).write_bytes((DATA / item).read_bytes())
    write(name / "policy.json", policy())
    write(name / "configurations.json", {
        "version": VERSION, "stages": CONFIGURATIONS, "seed": SEED, "as_of": corpus["snapshot_date"],
        "primary_top_k": TOP_K, "global_candidate_limit": 5 * TOP_K, "per_authority_candidate_limit": 3 * TOP_K,
        "expansion": "B2/B3 authorized same-document header and immediate neighbors",
        "baseline_context": "Two best exact lines across primary hits, one line per source",
        "governed_context": "Selected exact field excerpts from covered facets",
        "engine": "local hash embeddings; deterministic extractive renderer; no hosted client",
        "latency_scope": "warm store; per-case execution incl retrieval; excludes initialization, warm-up and rubric",
    })
    files = (*ASSETS, "policy.json", "configurations.json")
    write(name / "freeze.json", {
        "version": VERSION, "case_count": len(benchmark["cases"]), "document_count": len(chunks),
        "files": {item: digest((name / item).read_bytes()) for item in files},
        "runtime_source_sha256": {file: digest((ROOT / file).read_bytes()) for file in SOURCES},
    })
    review = [{"label": case, "reviewer": None, "review_decision": None, "suggested_changes": None,
               "evidence_notes": None} for case in benchmark["cases"]]
    write(name / "annotation-review.json", {"status": "unreviewed", "cases": review})


def load_frozen(workspace: Path):
    folder = workspace / "frozen-v1"
    manifest = lock(folder)
    for file, expected in manifest["files"].items():
        if digest((folder / file).read_bytes()) != expected:
            raise ValueError(f"Frozen input changed: {file}")
    for file, expected in manifest["runtime_source_sha256"].items():
        if digest((ROOT / file).read_bytes()) != expected:
            raise ValueError(f"Frozen runtime changed: {file}")
    if read(folder / "policy.json") != policy():
        raise ValueError("Active access policy differs from the frozen snapshot.")
    return folder, manifest


def identity(case: dict) -> Input:
    return Input(case["case_id"], case["question"], case["principal_id"], PRINCIPALS[case["principal_id"]])


def run(workspace: Path, name: str, selected: list[str], fault_mode: bool) -> None:
    frozen, manifest = load_frozen(workspace)
    path = workspace / name
    path.mkdir()
    corpus = read(frozen / ASSETS[0])
    labels = read(frozen / ASSETS[1])["cases"]
    store, chunks, inventory = build_index(path / "vector-store", corpus)
    evidence = {row.chunk_id: row for row in chunks}
    as_of = date.fromisoformat(corpus["snapshot_date"])
    locked_hash = digest((frozen / "freeze.json").read_bytes())
    run_id = digest(json.dumps([locked_hash, name, selected, fault_mode]).encode())[:20]
    write(path / "run-manifest.json", {
        "id": run_id, "version": VERSION, "mode": "injected_faults" if fault_mode else "natural_local",
        "configurations": selected, "options_sha256": locked_hash, "inputs": manifest["files"],
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "packages": {key: metadata.version(key) for key in ("chromadb", "pydantic", "numpy", "fastapi")}},
        "seed": SEED, "as_of": as_of.isoformat(), "index_chunks": inventory["indexed_chunks"],
        "warmup_case": WARMUP.case_id, "primary_retrieval_budget": TOP_K,
        "generation_context_budget": 2,
    })
    for configuration in selected:
        warmup = execute(store, WARMUP, configuration, as_of)
        if warmup["decision"] == "error":
            raise RuntimeError(f"{configuration} warmup failed: {warmup['failure']}")
    rng = random.Random(SEED)
    output = []
    schedule = [(identity(case), case, None) for case in labels]
    if fault_mode:
        by_id = {case["case_id"]: case for case in labels}
        schedule = [(identity(by_id[key]), by_id[key], fault) for key, fault in (
            ("A01", "unsupported_extra"), ("A01", "invalid_citation"), ("A04", "altered_value"),
        )]
    with (path / "cases.jsonl").open("x", encoding="utf-8") as handle:
        for request, label, fault in schedule:
            order = list(selected)
            rng.shuffle(order)
            for configuration in order:
                row = execute(store, request, configuration, as_of, fault)
                row.update(run_id=run_id, scenario_class=label["scenario_class"], fault=fault)
                try:
                    row["rubric"] = evaluate(row, label, evidence)
                except Exception as error:
                    row["rubric"] = {"status": "evaluation_error", "error_type": type(error).__name__}
                output.append(row)
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                handle.flush()
    if fault_mode:
        write(path / "fault-comparison.json", [
            {key: row[key] for key in ("configuration", "case_id", "fault", "decision", "reason", "stages", "failure")}
            for row in output
        ])
    else:
        summary = summarize(output)
        write(path / "summary.json", {"run_id": run_id, "pilot_version": read(frozen / ASSETS[1])["version"],
                                      "corpus_version": corpus["version"], "annotation_status": "provisional",
                                      "scope": "exploratory natural-output pilot; aggregate only",
                                      "results": summary})
        by_id = {case["case_id"]: case for case in labels}
        write(path / "failure-analysis.json", [
            {"case_id": row["case_id"], "configuration": row["configuration"], "observed": row["decision"],
             "expected": by_id[row["case_id"]]["expected_governed_decision"], "reason": row["reason"],
             "failure": row["failure"], "false_withholding": row["rubric"].get("withheld", False)
                            and row["rubric"].get("expected_answerable", False),
             "required_fact_hits": row["rubric"].get("fact_hits"), "required_fact_total": row["rubric"].get("facts_required")}
            for row in output if not row["rubric"].get("exact_decision") or
            row["rubric"].get("fact_hits") != row["rubric"].get("facts_required") or row["failure"]
        ])
    failures = sum(row["failure"] is not None or row["rubric"]["status"] == "evaluation_error" for row in output)
    print(f"Runs={len(output)} failures={failures} run_id={run_id}")
    if failures:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("action", choices=("freeze", "run", "faults", "demo-index"))
    parser.add_argument("--name")
    parser.add_argument("--select", nargs="+", choices=tuple(CONFIGURATIONS), default=list(CONFIGURATIONS))
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    boundary = (ROOT.parent / ".operation-04-runtime").resolve()
    if (workspace != boundary and boundary not in workspace.parents) or workspace.drive != ROOT.drive:
        parser.error("Use the sibling .operation-04-runtime directory on the repository drive.")
    if os.environ.get("EMBEDDING_BACKEND", "local").strip().lower() != "local" or any(
        os.environ.get(key) for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")
    ):
        parser.error("Use the local embedding mode with no hosted credentials.")
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    workspace.mkdir(exist_ok=True, parents=True)
    if args.action == "freeze":
        freeze(workspace)
    elif args.action == "demo-index":
        frozen, _ = load_frozen(workspace)
        _, _, info = build_index(workspace / "demo-index", read(frozen / ASSETS[0]))
        print(f"Demo documents={info['documents']} chunks={info['indexed_chunks']}")
    else:
        fault = args.action == "faults"
        selected = ["B2", "B3"] if fault else args.select
        name = args.name or ("fault-run" if fault else "pilot-run")
        if not re.fullmatch(r"[a-z0-9-]{1,60}", name) or len(selected) != len(set(selected)):
            parser.error("Require a unique configuration list and a lowercase directory name.")
        run(workspace, name, selected, fault)


if __name__ == "__main__":
    main()