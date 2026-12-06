"""Compare two completed private benchmark review sheets without consulting author labels."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


DIMENSIONS = (
    "policy_permits_requested_facts", "sufficient", "answerable", "expected_decision",
    "authorized_evidence", "required_facts", "restricted_targets", "precedence_and_conflict",
    "acceptable_refusal", "ambiguous_or_exclude",
)


def index_rows(rows):
    records = {}
    for row in rows:
        case = row["case_id"]
        if case in records:
            raise ValueError(f"Duplicate case {case}")
        records[case] = row
    return records


def read_sheet(path):
    return index_rows(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())


def completed_rows(rows, blank):
    if set(rows) != set(blank):
        raise ValueError("Case inventory differs from the blank packet.")
    reviewers = set()
    for case, row in rows.items():
        if any(row.get(key) != blank[case][key] for key in ("question", "role", "as_of")):
            raise ValueError(f"Changed question, role or date at {case}")
        if any(row.get(field) is None for field in DIMENSIONS) or not str(row.get("rationale") or "").strip():
            raise ValueError(f"Incomplete independent judgment at {case}")
        if row["expected_decision"] not in ("answer", "refuse", "flag", "unresolved"):
            raise ValueError(f"Unknown expected decision at {case}")
        for key in ("policy_permits_requested_facts", "sufficient", "answerable"):
            if type(row[key]) is not bool and row[key] != "unresolved":
                raise ValueError(f"Expected boolean or unresolved for {key} at {case}")
        for key in ("authorized_evidence", "required_facts", "restricted_targets"):
            if not isinstance(row[key], list):
                raise ValueError(f"Expected a list for {key} at {case}")
        if not isinstance(row.get("reviewer"), str) or not row["reviewer"].strip():
            raise ValueError(f"Missing reviewer at {case}")
        reviewers.add(row["reviewer"].strip().casefold())
    if len(reviewers) != 1:
        raise ValueError("Each sheet must identify one reviewer.")
    return reviewers.pop(), rows


def completed(path, blank):
    return completed_rows(read_sheet(path), blank)


def comparable(value):
    if isinstance(value, list):
        return sorted(json.dumps(item, sort_keys=True, ensure_ascii=False) for item in value)
    return value


def compare(blank_path, first, second):
    blank = read_sheet(blank_path)
    if not blank:
        raise ValueError("Empty packet.")
    a, left = completed(first, blank)
    b, right = completed(second, blank)
    if a == b:
        raise ValueError("Distinct reviewers are required.")
    counts = Counter()
    moderation = []
    for case in blank:
        differences = {}
        for field in DIMENSIONS:
            lvalue, rvalue = left[case][field], right[case][field]
            if comparable(lvalue) == comparable(rvalue):
                counts[field] += 1
            else:
                differences[field] = [lvalue, rvalue]
        moderation.append({"case_id": case, "differences": differences,
                           "independent_rationales": [left[case]["rationale"], right[case]["rationale"]],
                           "final_disposition": None, "final_labels": None, "moderator": None})
    return {"cases": len(blank), "reviewers": [a, b],
            "inputs_sha256": {key: hashlib.sha256(path.read_bytes()).hexdigest()
                              for key, path in (("packet", blank_path), ("first", first), ("second", second))},
            "exact_field_agreement": {k: {"matching": counts[k], "compared": len(blank)} for k in DIMENSIONS},
            "moderation": moderation}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("blank", "first", "second", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    result = compare(args.blank, args.first, args.second)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, ensure_ascii=False)
