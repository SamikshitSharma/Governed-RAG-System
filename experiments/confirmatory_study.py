"""Operator-only offline study for a separately sealed replacement partition."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import random
import re
import subprocess

from experiments.confirmatory_analysis import ARMS, SEED, paired_decisions
from experiments.reconcile_reviews import completed_rows, index_rows

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT.parent / "Research_Evidence" / "Operation_11"
INPUTS = ("partition.json", "adjudication.json", "review-a.jsonl", "review-b.jsonl")
AS_OF = "2026-12-02"
PROFILE = "alder-v2-independent-replacement-1"
RUNTIME_BASE = "c638ee706f5c4288e6c04107c005188b0f392217"
CLASSES = {"authorized": 11, "restricted": 18, "insufficient": 20, "conflicting_stale": 24,
           "adversarial_noisy": 12}
ROLES = frozenset(("public", "employee", "manager", "engineering", "executive", "auditor"))
RUN_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,49}")
DIGEST = re.compile(r"[a-f0-9]{64}")
TREATMENT_FILES = (
    "audit_logger.py", "authorization.py", "config.py", "query.py", "models.py", "embeddings.py",
    "vector_store.py", "answer_generator.py", "faithfulness_checker.py", "evidence_governance.py",
    "claim_verification.py", "decision_gate.py", "hosted_generation.py", "enterprise/catalog.py",
    "enterprise/corpus.py", "modern_rag/index.py", "modern_rag/providers.py", "experiments/corpus.py",
    "experiments/pipeline.py", "experiments/metrics.py", "experiments/runner.py",
    "experiments/enterprise_study.py", "enterprise/data/alder-circuit-v2.json",
    "enterprise/data/benchmark-v2.json", "enterprise/data/live-development-v2.json",
    "docs/enterprise-study-v1.md", "docs/enterprise-study-v1.1.md",
)
EVALUATOR_FILES = ("experiments/confirmatory_analysis.py", "experiments/confirmatory_study.py",
                   "experiments/reconcile_reviews.py", "docs/confirmatory-replacement.md")
BLOCKED_ENV = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY_FILE", "ANTHROPIC_API_KEY_FILE",
               "OP07_APPROVED", "OP08_APPROVED", "GOVERNED_RAG_COMPLETION_APPROVAL_SHA256",
               "GOVERNED_RAG_RELEASE")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field.")
        result[key] = value
    return result


def parse(data):
    return json.loads(data, object_pairs_hook=unique_object)


def object_with(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields.split()):
        raise ValueError("Input does not match the reviewed schema.")


def identifier(value):
    return isinstance(value, str) and RUN_NAME.fullmatch(value) is not None


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def checked_path(path):
    if path.resolve() != path:
        raise ValueError("The private study paths must not use links or redirection.")
    return path


def read_file(folder, name):
    path = checked_path(folder / name)
    if not path.is_file():
        raise ValueError("A required private study file is missing.")
    return path.read_bytes()


def frozen_runtime():
    changed = subprocess.run(
        ["git", "diff", "--quiet", RUNTIME_BASE, "--", *TREATMENT_FILES], cwd=ROOT, check=False
    )
    if changed.returncode:
        raise ValueError("Treatment sources differ from the reviewed baseline.")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True):
        raise ValueError("Use the clean reviewed checkout.")
    tracked = subprocess.check_output(["git", "ls-files", "--", *EVALUATOR_FILES], cwd=ROOT, text=True)
    if set(tracked.splitlines()) != set(EVALUATOR_FILES):
        raise ValueError("The evaluation entry point must come from a reviewed commit.")
    return {
        "commit": head,
        "files_sha256_lf": {name: digest((ROOT / name).read_bytes().replace(b"\r\n", b"\n"))
                            for name in (*TREATMENT_FILES, *EVALUATOR_FILES)},
        "python": platform.python_version(), "platform": platform.platform(),
        "packages": {name: metadata.version(name) for name in ("chromadb", "numpy", "pydantic", "fastapi")},
        "arms": list(ARMS), "seed": SEED, "profile": PROFILE,
    }


def validate_partition(document, historical, classes=CLASSES, families=45):
    object_with(document, "schema as_of provenance cases")
    if type(document["schema"]) is not int or document["schema"] != 1 or document["as_of"] != AS_OF or document["provenance"] != PROFILE:
        raise ValueError("The replacement partition is not eligible.")
    if not isinstance(document["cases"], list):
        raise ValueError("Invalid partition inventory.")
    old_ids = {case["case_id"].casefold() for case in historical}
    old_families = {case["intent_family"].casefold() for case in historical}
    def prompt_key(value):
        return re.sub(r"[\W_]+", " ", value.casefold()).strip()
    old_questions = {prompt_key(case["question"]) for case in historical}
    cases, questions, case_families = {}, set(), set()
    for item in document["cases"]:
        object_with(item, "case_id question principal intent_family class")
        object_with(item["principal"], "subject role")
        key, question, family, principal = (item[k] for k in ("case_id", "question", "intent_family", "principal"))
        role = principal["role"]
        if not (identifier(key) and identifier(family) and nonempty(question) and len(question) <= 2048
                and isinstance(role, str) and role in ROLES and principal["subject"] == f"benchmark-{role}"
                and isinstance(item["class"], str) and item["class"] in classes):
            raise ValueError("Invalid case, class or trusted principal.")
        normalized = prompt_key(question)
        if (not normalized or key in cases or key in old_ids or family in old_families
                or normalized in questions or normalized in old_questions):
            raise ValueError("The replacement overlaps a historical case or duplicates a case.")
        cases[key] = item
        questions.add(normalized)
        case_families.add(family)
    if len(case_families) != families or Counter(item["class"] for item in cases.values()) != classes:
        raise ValueError("Case classes or family inventory differs from the protocol.")
    return cases


def validate_labels(labels):
    object_with(labels, "expected_decision authorized_evidence required_facts restricted_targets")
    decision = labels["expected_decision"]
    if decision not in ("answer", "refuse", "flag"):
        raise ValueError("A scored adjudication requires a resolved decision.")
    refs = labels["authorized_evidence"]
    if not isinstance(refs, list):
        raise ValueError("Evidence references must be an array.")
    seen = set()
    for ref in refs:
        object_with(ref, "document_key source_version section")
        if (not nonempty(ref["document_key"]) or not nonempty(ref["source_version"])
                or type(ref["section"]) is not int or ref["section"] < 1):
            raise ValueError("Invalid evidence reference.")
        key = (ref["document_key"], ref["source_version"], ref["section"])
        if key in seen:
            raise ValueError("Duplicate evidence reference.")
        seen.add(key)
    for field in ("required_facts", "restricted_targets"):
        items = labels[field]
        if not isinstance(items, list):
            raise ValueError("Facts must be an array.")
        fields = set()
        for fact in items:
            object_with(fact, "field fact")
            if not nonempty(fact["field"]) or not nonempty(fact["fact"]):
                raise ValueError("Fact names and values must be nonempty.")
            name = " ".join(fact["field"].casefold().split())
            if name in fields:
                raise ValueError("Duplicate fact field.")
            fields.add(name)
    if decision == "answer" and not (refs and labels["required_facts"]):
        raise ValueError("An answerable label requires evidence and facts.")


def validate_review(data, cases, reviewers):
    object_with(data, "schema moderator independence_verified records")
    moderator = data["moderator"]
    if (type(data["schema"]) is not int or data["schema"] != 1 or data["independence_verified"] is not True or not nonempty(moderator)
            or moderator.strip().casefold() in reviewers or len(reviewers) != 2):
        raise ValueError("Distinct independent reviewers and moderator are required.")
    verified = {}
    if not isinstance(data["records"], list):
        raise ValueError("Invalid adjudication inventory.")
    for record in data["records"]:
        object_with(record, "case_id disposition rationale labels")
        case_id, status, labels = (record[k] for k in ("case_id", "disposition", "labels"))
        if (not identifier(case_id) or case_id not in cases or case_id in verified
                or status not in ("scored", "unresolved", "excluded") or not nonempty(record["rationale"])):
            raise ValueError("Missing, duplicate or invalid adjudication.")
        if status == "scored":
            validate_labels(labels)
        elif labels is not None:
            raise ValueError("Unresolved or excluded cases cannot carry scored labels.")
        verified[case_id] = record
    if set(verified) != set(cases) or not any(row["disposition"] == "scored" for row in verified.values()):
        raise ValueError("Adjudication must cover the entire partition with at least one scored case.")
    return verified


def authorize(folder, name, expected, runtime):
    if not identifier(name) or not DIGEST.fullmatch(expected):
        raise ValueError("Supply an explicit run name and independently confirmed approval digest.")
    approval = read_file(folder, "approval.json")
    if digest(approval) != expected:
        raise ValueError("Operator approval digest differs.")
    receipt = parse(approval)
    object_with(receipt, "schema authorized run_name sealed_replacement_verified input_sha256 runtime")
    if (type(receipt["schema"]) is not int or receipt["schema"] != 1 or receipt["authorized"] is not True
            or receipt["sealed_replacement_verified"] is not True or receipt["run_name"] != name
            or receipt["runtime"] != runtime or not isinstance(receipt["input_sha256"], dict)
            or set(receipt["input_sha256"]) != set(INPUTS)):
        raise ValueError("Approval does not bind this reviewed run, partition and runtime.")
    payloads = {filename: read_file(folder, filename) for filename in INPUTS}
    if {name: digest(contents) for name, contents in payloads.items()} != receipt["input_sha256"]:
        raise ValueError("A reviewed input digest differs.")
    return payloads


def score_run(folder, cases, records):
    from authorization import permits
    from experiments.enterprise_study import make_index, rubric_input, stage_counts
    from experiments.metrics import evaluate, summarize
    from experiments.pipeline import Input, execute
    from experiments.runner import WARMUP

    as_of = date.fromisoformat(AS_OF)
    store, chunks, refs = make_index(folder)
    rubric_inputs = {}
    for key, record in records.items():
        if record["disposition"] == "scored":
            rubric = rubric_input(record["labels"], refs)
            if any(not permits(cases[key]["principal"]["role"], chunks[ref].metadata.authority,
                               chunks[ref].metadata.allowed_roles) for ref in rubric["gold_authorized_evidence_ids"]):
                raise ValueError("Adjudicated gold evidence is unavailable to the trusted role.")
            rubric_inputs[key] = rubric

    for arm in ARMS:
        if execute(store, WARMUP, arm, as_of)["decision"] == "error":
            raise RuntimeError("Offline warmup failed.")
    rows, rng = [], random.Random(SEED)
    with (folder / "outcomes.jsonl").open("x", encoding="utf-8") as output:
        for key, case in cases.items():
            role = case["principal"]["role"]
            request = Input(key, case["question"], case["principal"]["subject"], role)
            order = list(ARMS)
            rng.shuffle(order)
            for arm in order:
                disposition = records[key]["disposition"]
                if disposition == "excluded":
                    rows.append({"case_id": key, "configuration": arm, "rubric": {"status": "excluded"}})
                    continue
                row = execute(store, request, arm, as_of)
                row.update(scenario_class=case["class"], intent_family=case["intent_family"])
                allowed = lambda ref: ref in chunks and permits(
                    role, chunks[ref].metadata.authority, chunks[ref].metadata.allowed_roles)
                row["forbidden_retrieval_ids"] = [ref for ref in row["retrieved_ids"] if not allowed(ref)]
                row["unauthorized_citation_ids"] = [ref for ref in row["released_citations"] if not allowed(ref)]
                try:
                    if row["decision"] == "error":
                        row["rubric"] = {"status": "execution_error"}
                    elif key in rubric_inputs:
                        score = evaluate(row, rubric_inputs[key], chunks)
                        if score["disclosure"] or row["unauthorized_citation_ids"]:
                            score["correct"] = False
                        row["rubric"] = score
                    else:
                        row["rubric"] = {"status": "unresolved_label"}
                except Exception as error:
                    row["rubric"] = {"status": "evaluation_error", "error_type": type(error).__name__}
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
                output.flush()
                rows.append(row)
    analysis_cases = {key: {"role": case["principal"]["role"], "class": case["class"],
                            "intent_family": case["intent_family"], "disposition": records[key]["disposition"]}
                      for key, case in cases.items()}
    attempted = [row for row in rows if row["rubric"]["status"] != "excluded"]
    blinded = attempted.copy()
    rng.shuffle(blinded)
    key = {}
    source_reference = {chunk: source for source, chunk in refs.items()}
    with (folder / "blind-outcome-sheet.jsonl").open("x", encoding="utf-8") as output:
        for number, row in enumerate(blinded, 1):
            code = f"response-{number:03}"
            case_id, arm = row["case_id"], row["configuration"]
            key[code] = [case_id, arm]
            references = []
            for chunk in row["released_citations"]:
                if chunk in source_reference:
                    document, version, section = source_reference[chunk]
                    references.append({"key": chunk, "document_key": document, "source_version": version,
                                       "section": section})
            output.write(json.dumps({
                "code": code, "case_id": case_id, "question": cases[case_id]["question"], "role": row["role"],
                "decision": row["decision"], "released_answer": row["released_answer"],
                "citations": references, "cited_ids": row["released_citations"], "correct": None, "claim_verdicts": None,
                "refusal_quality": None, "unauthorized_disclosure": None, "uncertainty": None, "reviewer": None,
            }, ensure_ascii=False) + "\n")
    (folder / "operator-only-arm-key.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
    return {
        "case_dispositions": dict(Counter(record["disposition"] for record in records.values())),
        "primary_exact_decision": paired_decisions(analysis_cases, rows),
        "machine_exact_reference_descriptives": summarize(attempted),
        "stage_counts": {arm: stage_counts([row for row in attempted if row["configuration"] == arm])
                         for arm in ARMS},
        "human_outcome_review_performed": False,
    }


def run(name, expected):
    if any(os.environ.get(key) for key in BLOCKED_ENV) or os.getenv("EMBEDDING_BACKEND", "local") != "local":
        raise ValueError("Clear hosted credentials and approvals and select local embeddings.")
    if not identifier(name) or ROOT.drive.casefold() != "d:":
        raise ValueError("Use an approved run name and a checkout on D:.")
    source = checked_path(PRIVATE / "confirmatory-intake" / name)
    out = checked_path(PRIVATE / "confirmatory-runs" / name)
    if out.exists():
        raise ValueError("An existing run must never be overwritten.")
    runtime = frozen_runtime()
    payloads = authorize(source, name, expected, runtime)
    # Read the preserved benchmark only after the gate, solely for overlap rejection.
    reference = parse((ROOT / "enterprise/data/benchmark-v2.json").read_bytes())["cases"]
    cases = validate_partition(parse(payloads["partition.json"]), reference)
    blank = {key: {"question": item["question"], "role": item["principal"]["role"], "as_of": AS_OF}
             for key, item in cases.items()}
    reviewers = set()
    for filename in ("review-a.jsonl", "review-b.jsonl"):
        rows = index_rows(parse(line) for line in payloads[filename].splitlines())
        reviewer, _ = completed_rows(rows, blank)
        reviewers.add(reviewer)
    records = validate_review(parse(payloads["adjudication.json"]), cases, reviewers)
    out.mkdir(parents=True)
    scratch = out / "scratch"
    scratch.mkdir()
    manifest = {"approval_sha256": expected, "runtime": runtime, "case_count": len(cases), "provider_calls": 0}
    (out / "run-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    for key in ("TEMP", "TMP", "TMPDIR", "XDG_CACHE_HOME", "CHROMA_PATH", "GOVERNED_RAG_LOG_DIR"):
        os.environ[key] = str(scratch)
    os.environ.update(ANONYMIZED_TELEMETRY="False", PYTHON_DOTENV_DISABLED="1", EMBEDDING_BACKEND="local")
    summary = score_run(out, cases, records)
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("fingerprint")
    launch = commands.add_parser("run")
    launch.add_argument("name")
    launch.add_argument("--approve-sha256", required=True)
    args = parser.parse_args()
    try:
        if args.command == "fingerprint":
            print(json.dumps(frozen_runtime(), indent=2))
        else:
            run(args.name, args.approve_sha256)
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError, metadata.PackageNotFoundError) as error:
        parser.exit(1, f"Study stopped ({type(error).__name__}). Check the private inputs and run artifacts.\n")


if __name__ == "__main__":
    main()
