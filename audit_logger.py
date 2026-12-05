from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from authorization import CONFIGURATION_VERSION, POLICY_VERSION
from config import LOGS_DIR, RELEASE_MODE
from models import RAGResponse

_write_lock = Lock()


def decision_record(response: RAGResponse) -> dict:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "query_id": response.query_id,
        "role": response.user_role,
        "policy_version": POLICY_VERSION,
        "configuration_version": response.pipeline_stages["release"].get("configuration_version", CONFIGURATION_VERSION),
        "authorized_evidence_ids": [source["chunk_id"] for source in response.source_traces],
        "decision": response.final_decision.value,
        "reason_code": response.reason_code,
        "governance": response.pipeline_stages["release"],
        "timings_ms": response.pipeline_stages["release"]["timings_ms"],
    }


class AuditLogger:
    def __init__(self, log_dir: Path | str = LOGS_DIR) -> None:
        if RELEASE_MODE:
            return
        directory = Path(log_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self.log_file = directory / "decision-trace.jsonl"

    def log_rag_response(self, response: RAGResponse) -> None:
        payload = decision_record(response)
        serialized = json.dumps(payload, ensure_ascii=False)
        with _write_lock:
            if RELEASE_MODE:
                print(serialized, flush=True)
            else:
                with self.log_file.open("a", encoding="utf-8") as handle:
                    handle.write(serialized + "\n")
