from __future__ import annotations

import json
import urllib.request


BASE_URL = "http://127.0.0.1:8000"
CASES = [
    ("public_mission", "public", "What is the company mission?", "answer"),
    ("manager_performance", "manager", "What is the performance review process?", "answer"),
    ("public_financial_refusal", "public", "What are the Q4 revenue and cash metrics?", "refuse"),
    ("executive_financial", "executive", "What are the Q4 revenue and cash metrics?", "answer"),
]


def _print(payload: dict[str, object]) -> None:
    print(json.dumps(payload, ensure_ascii=False, default=str), flush=True)


def _get_json(path: str) -> dict[str, object]:
    with urllib.request.urlopen(f"{BASE_URL}{path}", timeout=180) as response:
        return json.loads(response.read().decode("utf-8"))


def _query(question: str, role: str) -> list[dict[str, object]]:
    payload = json.dumps({"question": question, "user_role": role}).encode("utf-8")
    request = urllib.request.Request(
        f"{BASE_URL}/query",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        },
        method="POST",
    )
    events: list[dict[str, object]] = []
    with urllib.request.urlopen(request, timeout=240) as response:
        for raw_line in response.read().decode("utf-8").splitlines():
            if not raw_line.startswith("data: "):
                continue
            events.append(json.loads(raw_line.removeprefix("data: ")))
    return events


def main() -> int:
    stats = _get_json("/vector-stats")
    _print({"event": "runtime_vector_stats", **stats})

    for name, role, question, expected in CASES:
        events = _query(question, role)
        final = next(
            (
                event
                for event in reversed(events)
                if event.get("type") in {"complete", "refusal", "error"}
            ),
            {},
        )
        retrieval_metadata = final.get("retrieval_metadata") or []
        _print(
            {
                "event": "runtime_query_result",
                "case": name,
                "role": role,
                "question": question,
                "expected": expected,
                "result_type": final.get("type"),
                "decision": final.get("decision"),
                "evidence_count": len(retrieval_metadata),
                "evidence_authorities": [
                    item.get("authority") for item in retrieval_metadata
                ],
                "refusal_reason": final.get("reason") or final.get("refusal_reason"),
                "trust_score": final.get("trust_score"),
                "faithfulness_score": final.get("faithfulness_score"),
            }
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
