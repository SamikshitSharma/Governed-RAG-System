"""Paired family-bootstrap estimates for the frozen offline comparison."""
from __future__ import annotations

from collections import defaultdict
import random

ARMS = ("B0", "B1", "B2", "B3")
CONTRASTS = (("B1", "B0"), ("B2", "B1"), ("B3", "B2"), ("B3", "B0"))
SEED = 417
DRAWS = 10_000


def percentile(ordered, probability):
    position = (len(ordered) - 1) * probability
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def family_interval(totals, draws=DRAWS):
    """Pool case counts within each replicate, weighting sampled families by size."""
    if len(totals) < 2:
        return {"interval_95": None, "draws_attempted": 0, "undefined_draws": 0}
    rng = random.Random(SEED)
    valid = []
    for _ in range(draws):
        sample = rng.choices(totals, k=len(totals))
        left, right, denominator = map(sum, zip(*sample))
        if denominator:
            valid.append((left - right) / denominator)
    valid.sort()
    return {"interval_95": [percentile(valid, .025), percentile(valid, .975)] if valid else None,
            "draws_attempted": draws, "undefined_draws": draws - len(valid)}


def paired_decisions(cases, rows):
    """Analyze exact terminal decisions; keep unknown labels and failures visible."""
    indexed = {}
    for row in rows:
        key = row["case_id"], row["configuration"]
        if key in indexed:
            raise ValueError("Duplicate experimental result.")
        indexed[key] = row["rubric"]
    if set(indexed) != {(case_id, arm) for case_id in cases for arm in ARMS}:
        raise ValueError("Experimental result inventory differs from frozen cases and arms.")

    def compare(left, right, members):
        families = defaultdict(list)
        excluded = unresolved = unresolved_failed_pairs = failed_pairs = 0
        for case_id, case in members:
            status = case["disposition"]
            if status == "excluded":
                excluded += 1
                continue
            a, b = indexed[case_id, left], indexed[case_id, right]
            if status == "unresolved":
                unresolved += 1
                unresolved_failed_pairs += any(
                    score["status"] in {"execution_error", "evaluation_error"} for score in (a, b)
                )
                continue
            if a["status"] != "scored" or b["status"] != "scored":
                failed_pairs += 1
                continue
            families[case["intent_family"]].append((int(a["exact_decision"]), int(b["exact_decision"])))
        totals = [
            (sum(a for a, _ in values), sum(b for _, b in values), len(values))
            for _, values in sorted(families.items())
        ]
        lhits, rhits, denominator = (tuple(map(sum, zip(*totals))) if totals else (0, 0, 0))
        uncertain = unresolved - unresolved_failed_pairs
        sensitivity_n = denominator + uncertain
        return {
            "left_correct": lhits, "right_correct": rhits, "paired_evaluable_cases": denominator,
            "evaluable_families": len(families), "frozen_cases": len(members),
            "excluded_cases": excluded, "unresolved_labels": unresolved, "failed_pairs_with_labels": failed_pairs,
            "failed_pairs_without_labels": unresolved_failed_pairs,
            "difference": (lhits - rhits) / denominator if denominator else None,
            **family_interval(totals),
            "unresolved_label_sensitivity": {
                "denominator_including_unresolved": sensitivity_n,
                "left_rate_if_all_incorrect": lhits / sensitivity_n if sensitivity_n else None,
                "left_rate_if_all_correct": (lhits + uncertain) / sensitivity_n if sensitivity_n else None,
                "right_rate_if_all_incorrect": rhits / sensitivity_n if sensitivity_n else None,
                "right_rate_if_all_correct": (rhits + uncertain) / sensitivity_n if sensitivity_n else None,
                "difference_bounds": [(lhits - rhits - uncertain) / sensitivity_n,
                                      (lhits - rhits + uncertain) / sensitivity_n] if sensitivity_n else None,
            },
        }

    members = list(cases.items())
    strata = {"overall": members}
    for field in ("class", "role"):
        for value in sorted({case[field] for case in cases.values()}):
            strata[f"{field}:{value}"] = [(key, case) for key, case in members if case[field] == value]
    return {name: {f"{left}-{right}": compare(left, right, group) for left, right in CONTRASTS}
            for name, group in strata.items()}
