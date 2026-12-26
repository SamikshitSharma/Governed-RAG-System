"""Operator-only configuration ladder. Nothing here is registered as an API route."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from time import perf_counter

from answer_generator import AnswerGenerator
from audit_logger import decision_record
from authorization import permits
from evidence_governance import LocalEvidenceAssessor
from models import RetrievedDocument
from query import _assess, _authorized, generation_evidence, run_query

TOP_K = 5
CONFIGURATIONS = {
    "B0": {"authorize": False, "assessment": False, "verification": False, "audit": False},
    "B1": {"authorize": True, "assessment": False, "verification": False, "audit": False},
    "B2": {"authorize": True, "assessment": True, "verification": False, "audit": False},
    "B3": {"authorize": True, "assessment": True, "verification": True, "audit": True},
}


@dataclass(frozen=True)
class Input:
    case_id: str
    question: str
    principal_id: str
    role: str


class MemoryAudit:
    record = None

    def log_rag_response(self, response):
        self.record = decision_record(response)


def _unrestricted(store, question: str) -> list[RetrievedDocument]:
    candidates = store.collection.query(
        query_embeddings=[store.embedder.generate_embedding(question)],
        n_results=5 * TOP_K, include=["documents", "metadatas", "distances"],
    )
    rows = []
    for chunk_id, body, metadata, distance in zip(
        candidates["ids"][0], candidates["documents"][0], candidates["metadatas"][0], candidates["distances"][0],
    ):
        record = store._deserialize_metadata(metadata)
        score = store._score_similarity(question, body, max(0.0, 1.0 - distance), record)
        rows.append(RetrievedDocument(chunk_id, body, score, record))
    return sorted(rows, key=lambda row: (-row.similarity_score, row.chunk_id))[:TOP_K]


def _ordinary_context(question: str, documents: list[RetrievedDocument]) -> list[RetrievedDocument]:
    words = set(re.findall(r"[a-z0-9]+", question.lower())) - {"what", "is", "are", "the", "a", "and"}
    extracts = []
    for rank, document in enumerate(documents):
        lines = [line.strip() for line in document.text.splitlines() if line.strip()]
        if not lines:
            continue
        score = lambda line: len(words & set(re.findall(r"[a-z0-9]+", line.lower())))
        chosen = max(lines, key=score)
        extracts.append((-score(chosen), rank, replace(document, text=chosen)))
    return [item[2] for item in sorted(extracts, key=lambda row: row[:2])[:2]]


class FaultGenerator(AnswerGenerator):
    def __init__(self, fault: str):
        super().__init__(governed=True)
        self.fault = fault

    def generate(self, query, documents, max_tokens=800):
        result = super().generate(query, documents, max_tokens)
        if self.fault == "unsupported_extra":
            return replace(result, answer_text=result.answer_text + "\n- The warehouse levitates. [Document 1]")
        if self.fault == "invalid_citation":
            return replace(result, answer_text=result.answer_text.replace("[Document 1]", "[Document 999]"),
                           cited_chunks=["synthetic-missing-citation"])
        if self.fault == "altered_value":
            if "17 minutes" not in result.answer_text:
                raise ValueError("Fault fixture did not reach the intended draft.")
            return replace(result, answer_text=result.answer_text.replace("17 minutes", "71 minutes"))
        raise ValueError("Unknown synthetic fault.")


def execute(store, request: Input, configuration: str, as_of: date, fault: str | None = None) -> dict:
    cfg = CONFIGURATIONS[configuration]
    started = perf_counter()
    observer = MemoryAudit()
    row = {
        "case_id": request.case_id, "principal_id": request.principal_id, "role": request.role,
        "configuration": configuration, "retrieved_ids": [], "assessment_context_ids": [],
        "generation_ids": [], "generation_characters": 0, "generation_invoked": False,
        "restricted_generation_ids": [], "stages": {"authorization": "not_run", "assessment": "not_run",
            "conflict": "not_run", "verification": "not_run", "repair_attempts": 0},
        "timings_ms": {}, "decision": "error", "reason": "execution_error", "failure": None,
        "released_answer": None, "released_citations": [], "operational_trace": None,
    }

    def observe(stage, records):
        column = {"retrieved": "retrieved_ids", "assessment_context": "assessment_context_ids",
                  "generation_context": "generation_ids"}[stage]
        row[column] = [document.chunk_id for document in records]
        if stage == "retrieved" and cfg["authorize"]:
            row["stages"]["authorization"] = "checked"
        if stage == "generation_context":
            row["generation_invoked"] = True
            row["generation_characters"] = sum(len(document.text) for document in records)
            row["restricted_generation_ids"] = [
                document.chunk_id for document in records
                if not permits(request.role, document.metadata.authority, document.metadata.allowed_roles)
            ]

    assessor = LocalEvidenceAssessor(as_of)
    generator = FaultGenerator(fault) if fault else AnswerGenerator(governed=True)
    phase = "retrieval"
    try:
        if configuration == "B3":
            phase = "full_pipeline"
            response = run_query(request.question, request.principal_id, request.role, TOP_K, store=store,
                                 assessor=assessor, generator=generator, audit=observer, observe=observe)
            release = response.pipeline_stages["release"]
            row["stages"].update(assessment=release["evidence_status"], conflict=release["conflict_status"],
                                 verification=release["verification_status"], repair_attempts=release["repair_attempts"])
            row["timings_ms"] = release["timings_ms"]
            row["decision"], row["reason"] = response.final_decision.value, response.reason_code
            row["operational_trace"] = observer.record
            if response.generated_answer is not None:
                row["released_answer"] = response.response_text
                row["released_citations"] = response.generated_answer.cited_chunks
            if row["reason"] == "authorization_denied":
                row["stages"]["authorization"] = "denied"
        else:
            hits = store.retrieve(request.question, request.role, TOP_K).documents if cfg["authorize"] else _unrestricted(store, request.question)
            observe("retrieved", hits)
            row["timings_ms"]["retrieval"] = round((perf_counter() - started) * 1000, 3)
            if cfg["authorize"] and not _authorized(hits, request.role):
                row["stages"]["authorization"] = "denied"
                row["decision"], row["reason"] = "refuse", "authorization_denied"
                return row
            phase = "assessment" if cfg["assessment"] else "selection"
            tick = perf_counter()
            if cfg["assessment"]:
                context = store.evidence_context(hits, request.role)
                if not _authorized(context, request.role):
                    row["stages"]["authorization"] = "denied"
                    row["decision"], row["reason"] = "refuse", "authorization_denied"
                    return row
                row["timings_ms"]["retrieval"] = round((perf_counter() - started) * 1000, 3)
                observe("assessment_context", context)
                tick = perf_counter()
                assessment = _assess(request.question, tuple(context), assessor)
                row["timings_ms"]["assessment"] = round((perf_counter() - tick) * 1000, 3)
                row["stages"].update(assessment=assessment.status, conflict=assessment.conflict)
                if assessment.status != "sufficient":
                    row["decision"] = "refuse" if assessment.status == "insufficient" else "flag"
                    row["reason"] = assessment.reason_code
                    return row
                context = generation_evidence(context, assessment)
            else:
                context = _ordinary_context(request.question, hits)
                row["timings_ms"]["selection"] = round((perf_counter() - tick) * 1000, 3)
            if not context:
                row["decision"], row["reason"] = "no_answer", "empty_retrieval"
                return row
            phase = "generation"
            tick = perf_counter()
            observe("generation_context", context)
            draft = generator.generate(request.question, context)
            row["timings_ms"]["generation"] = round((perf_counter() - tick) * 1000, 3)
            row["decision"], row["reason"] = "answer", "ungated_extract"
            row["released_answer"], row["released_citations"] = draft.answer_text, draft.cited_chunks
    except Exception as error:
        row.update(decision="error", reason="execution_error",
                   failure={"phase": phase, "error_type": type(error).__name__})
    finally:
        row["end_to_end_ms"] = round((perf_counter() - started) * 1000, 3)
        for stage in ("retrieval", "selection", "assessment", "generation", "verification"):
            row["timings_ms"].setdefault(stage, None)
        row["trace_complete"] = (row["decision"] != "error" or row["failure"] is not None) and (
            row["generation_invoked"] == bool(row["generation_ids"])
        )
    return row