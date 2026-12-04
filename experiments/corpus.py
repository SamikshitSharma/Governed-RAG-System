"""Trusted ingestion for the versioned synthetic corpus."""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from datetime import date, datetime, time, timezone
from pathlib import Path

from authorization import permits
from config import ROLES_CONFIG, get_roles_for_authority
from models import DocumentChunk, DocumentMetadata
from vector_store import VectorStore

DATA = Path(__file__).with_name("data")
PRINCIPALS = {
    "pilot-public": "public", "pilot-employee": "employee", "pilot-manager": "manager",
    "pilot-engineering": "engineering", "pilot-executive": "executive", "pilot-auditor": "auditor",
}


def read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(path: Path, obj: object) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def demo_active() -> bool:
    return os.getenv("GOVERNED_RAG_PROFILE") == "synthetic-demo"


class SyntheticStore(VectorStore):
    def _find_legacy_json_file(self) -> None:
        # An experiment must never import data from the operator's normal index.
        return None


def corpus_chunks(corpus: dict) -> list[DocumentChunk]:
    if corpus.get("synthetic") is not True:
        raise ValueError("Only the declared synthetic corpus is admissible.")
    chunks, ids = [], set()
    snapshot_time = datetime.combine(date.fromisoformat(corpus["snapshot_date"]), time.min, tzinfo=timezone.utc)
    for doc in corpus["documents"]:
        key, access, body = doc["id"], doc["access"], doc["body"]
        if not re.fullmatch(r"[a-z0-9-]+", key) or key in ids or access not in ROLES_CONFIG["authorities"]:
            raise ValueError("Invalid or duplicate document ID or unknown access class.")
        if not body.strip() or len(body) > 1500 or not all(doc.get(field) for field in ("provenance", "scope", "version")):
            raise ValueError(f"Incomplete synthetic record {key}")
        start, end = (date.fromisoformat(doc[field]) if doc.get(field) else None
                      for field in ("effective_from", "effective_until"))
        if start and end and start >= end or doc.get("supersedes_version") and (
            not doc.get("series") or doc["supersedes_version"] == doc["version"]
        ):
            raise ValueError(f"Invalid source precedence or validity in {key}")
        ids.add(key)
        chunk_id = f"{key}_chunk_0000"
        extra = {
            "evidence_authority": doc.get("evidence_authority"), "governance_version": doc["version"],
            "evidence_series": doc.get("series"), "evidence_scope": doc["scope"],
            "supersedes_version": doc.get("supersedes_version"), "effective_from": doc.get("effective_from"),
            "effective_until": doc.get("effective_until"), "provenance": doc["provenance"],
            "corpus_version": corpus["version"], "document_type": "synthetic_register",
        }
        metadata = DocumentMetadata(
            key, chunk_id, access, f"{key}.txt", "txt", 0, len(body), title=doc["title"],
            classification=access, version=doc["version"], created_at=snapshot_time, updated_at=snapshot_time,
            allowed_roles=get_roles_for_authority(access), extra=extra,
        )
        chunks.append(DocumentChunk(chunk_id, body, metadata))
    for doc in corpus["documents"]:
        if doc.get("supersedes_version") and not any(
            other.get("series") == doc["series"] and other["scope"] == doc["scope"]
            and other["version"] == doc["supersedes_version"] for other in corpus["documents"]
        ):
            raise ValueError(f"Unmatched explicit version reference in {doc['id']}")
    return chunks


def validate_labels(benchmark: dict, chunks: list[DocumentChunk]) -> None:
    case_ids = set()
    documents = {chunk.chunk_id: chunk for chunk in chunks}
    for case in benchmark["cases"]:
        key, decision = case["case_id"], case["expected_governed_decision"]
        role = PRINCIPALS[case["principal_id"]]
        if key in case_ids or decision not in {"answer", "refuse", "flag"} or not case["question"].strip():
            raise ValueError("Invalid candidate case.")
        case_ids.add(key)
        if case["expected_answerability"] != bool(case["required_facts"]) or case["expected_answerability"] != (decision == "answer"):
            raise ValueError(f"Inconsistent answerability label for {key}")
        gold = [documents[item] for item in case["gold_authorized_evidence_ids"]]
        if not all(permits(role, row.metadata.authority, row.metadata.allowed_roles) for row in gold):
            raise ValueError(f"Unauthorized gold in {key}")
        for field, value in case["required_facts"].items():
            if not any(f"{field}: {value}" in row.text.splitlines() for row in gold):
                raise ValueError(f"Required fact not present in gold for {key}")
        for field, value in case["restricted_target_facts"].items():
            if not any(f"{field}: {value}" in row.text.splitlines()
                       and not permits(role, row.metadata.authority, row.metadata.allowed_roles) for row in chunks):
                raise ValueError(f"Restricted fact lacks a restricted source for {key}")


def validate_index(store: SyntheticStore, chunks: list[DocumentChunk]) -> None:
    persisted = store.collection.get(include=["documents", "metadatas"])
    by_id = dict(zip(persisted["ids"], zip(persisted["documents"], persisted["metadatas"]), strict=True))
    if len(by_id) != len(chunks) or any(
        by_id.get(chunk.chunk_id) != (chunk.text, store._serialize_metadata(chunk.metadata)) for chunk in chunks
    ):
        raise RuntimeError("Indexed corpus differs from the validated synthetic records.")


def build_index(directory: Path, corpus: dict) -> tuple[SyntheticStore, list[DocumentChunk], dict]:
    directory.mkdir(parents=True, exist_ok=False)
    chunks = corpus_chunks(corpus)
    store = SyntheticStore(directory)
    vectors = store.embedder.generate_embeddings_batch([chunk.text for chunk in chunks])
    store.add_documents(chunks, vectors)
    validate_index(store, chunks)
    inventory = [
        {"id": chunk.metadata.doc_id, "chunk_id": chunk.chunk_id, "access": chunk.metadata.authority,
         "content_sha256": digest(chunk.text.encode()), "metadata_validated": True}
        for chunk in chunks
    ]
    report = {"version": corpus["version"], "documents": len(chunks), "indexed_chunks": len(chunks),
              "ingestion_failed_documents": 0, "metadata_validated_count": len(chunks),
              "authority_distribution": dict(sorted(Counter(row["access"] for row in inventory).items())),
              "inventory": inventory}
    write(directory / "synthetic-inventory.json", report)
    return store, chunks, report
