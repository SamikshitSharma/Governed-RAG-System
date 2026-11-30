from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from authorization import CONFIGURATION_VERSION, POLICY_VERSION
from config import LOGS_DIR
from models import RAGResponse

_write_lock = Lock()


class AuditLogger:
    def __init__(self, log_dir: Path | str = LOGS_DIR) -> None:
        directory = Path(log_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self.log_file = directory / "decision-trace.jsonl"

    def log_rag_response(self, response: RAGResponse) -> None:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "query_id": response.query_id,
            "role": response.user_role,
            "policy_version": POLICY_VERSION,
            "configuration_version": CONFIGURATION_VERSION,
            "authorized_evidence_ids": [
                document.chunk_id for document in response.retrieval_result.documents
            ],
            "decision": response.final_decision.value,
            "reason_code": response.reason_code,
            "timings_ms": {
                "retrieval": round(response.retrieval_result.retrieval_time_ms, 2),
                "decision": round(response.governance_decision.decision_time_ms, 2),
                "generation": (
                    round(response.generated_answer.generation_time_ms, 2)
                    if response.generated_answer else None
                ),
                "total": round(response.total_latency_ms, 2),
            },
        }
        with _write_lock, self.log_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
