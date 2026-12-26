from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from time import perf_counter
from typing import Callable

from answer_generator import AnswerGenerator
from audit_logger import AuditLogger
from authorization import display_name, permits
from claim_verification import INTRO, LocalClaimVerifier, Verification, discard_unsupported
from config import TOP_K_RETRIEVAL, ensure_directories
from decision_gate import GovernanceLayer
from evidence_governance import EvidenceAssessor, EvidenceAssessment, LocalEvidenceAssessor, verbatim
from faithfulness_checker import FaithfulnessEvaluator
from hosted_generation import DraftRejected, MODEL
from models import DecisionType, RAGResponse, RetrievedDocument
from vector_store import VectorStore


def _source_traces(documents: list[RetrievedDocument]) -> list[dict[str, object]]:
    return [
        {
            "chunk_id": document.chunk_id,
            "document_name": display_name(document.metadata.source_file),
            "document_type": document.metadata.extra.get("document_type"),
            "page_number": document.metadata.extra.get("page_number"),
            "clause_type": document.metadata.extra.get("clause_type"),
            "similarity_score": round(document.similarity_score, 4),
            "authority": document.metadata.authority,
        }
        for document in documents
    ]


def _authorized(documents: list[RetrievedDocument], role: str) -> bool:
    return all(
        document.is_authorized and document.chunk_id == document.metadata.chunk_id
        and permits(role, document.metadata.authority, document.metadata.allowed_roles)
        for document in documents
    )


def _assess(question: str, documents: tuple[RetrievedDocument, ...], assessor: EvidenceAssessor | None = None) -> EvidenceAssessment:
    try:
        result = EvidenceAssessment.model_validate((assessor or LocalEvidenceAssessor()).assess(question, documents))
        entries = {document.chunk_id: document for document in documents}
        sources = {source.chunk_id: source for source in result.sources}
        if (
            not sources.keys() <= entries.keys() or not set(result.conflict_ids) <= entries.keys()
            or any(source.document_id != entries[chunk].metadata.doc_id for chunk, source in sources.items())
        ):
            raise ValueError("Unexpected assessment evidence.")
        if result.status == "sufficient":
            if (
                result.reason_code != "covered" or result.conflict == "unresolved"
                or not result.required or set(result.required) != set(result.covered)
                or {passage.facet for passage in result.passages} != set(result.required)
                or any(
                    passage.chunk_id not in sources
                    or sources[passage.chunk_id].validity not in {"valid", "unknown"}
                    or not verbatim(passage.text, entries[passage.chunk_id])
                    for passage in result.passages
                )
            ):
                raise ValueError("Inconsistent evidence assessment.")
        return result
    except Exception:
        return EvidenceAssessment(status="uncertain", reason_code="assessment_error")


def _verify(verifier, draft, evidence_ids: tuple[str, ...], assessment: EvidenceAssessment) -> Verification:
    try:
        result = Verification.model_validate(
            verifier.verify(draft.answer_text, draft.cited_chunks, evidence_ids, assessment)
        )
        if result.status == "verified":
            approved = {(passage.chunk_id, passage.text, passage.facet) for passage in assessment.passages}
            if (
                result.reason_code != "grounded_answer"
                or {claim.facet for claim in result.claims} != set(assessment.required)
                or {claim.chunk_id for claim in result.claims} != set(draft.cited_chunks)
                or any(claim.status != "supported" or (claim.chunk_id, claim.text, claim.facet) not in approved
                       for claim in result.claims)
            ):
                raise ValueError("Inconsistent verification.")
            lines = [f"- {claim.text} [Document {evidence_ids.index(claim.chunk_id) + 1}]" for claim in result.claims]
            if draft.answer_text.splitlines() != [INTRO, *lines]:
                raise ValueError("Unverified text in draft.")
        return result
    except Exception:
        return Verification(status="uncertain", reason_code="verification_uncertain")


def generation_evidence(context: list[RetrievedDocument], assessment: EvidenceAssessment) -> list[RetrievedDocument]:
    approved = defaultdict(list)
    for passage in assessment.passages:
        approved[passage.chunk_id].append(passage.text)
    return [replace(document, text="\n".join(approved[document.chunk_id]))
            for document in context if document.chunk_id in approved]


def run_query(
    query: str, user_id: str, user_role: str, top_k: int | None = None, *,
    store: VectorStore | None = None, assessor: EvidenceAssessor | None = None,
    generator: AnswerGenerator | None = None, audit: AuditLogger | None = None,
    observe: Callable[[str, list[RetrievedDocument]], None] | None = None,
) -> RAGResponse:
    ensure_directories()
    start = perf_counter()
    store = store or VectorStore()
    retrieval = store.retrieve(query, user_role, top_k or TOP_K_RETRIEVAL)
    if observe:
        observe("retrieved", retrieval.documents)
    context = store.evidence_context(retrieval.documents, user_role) if _authorized(retrieval.documents, user_role) else None
    allowed = context is not None and _authorized(context, user_role)
    if not allowed:
        retrieval = replace(
            retrieval, documents=[], retrieved_count=0, filtered_count=0, total_candidates=0,
            confidence_score=0.0, avg_similarity=0.0, top1_similarity=0.0, coverage_score=0.0,
        )
    diagnostic = GovernanceLayer().make_decision(retrieval, user_role)

    assessment = None
    verification = None
    generation_backend = None
    released = None
    traces = []
    faithfulness = None
    repair_attempts = 0
    timings = {"retrieval": round((perf_counter() - start) * 1000, 2)}
    decision, reason = DecisionType.REFUSE, "authorization_denied"
    if allowed:
        started = perf_counter()
        if observe:
            observe("assessment_context", context)
        assessment = _assess(query, tuple(context), assessor)
        timings["assessment"] = round((perf_counter() - started) * 1000, 2)
        decision, reason = DecisionType.REFUSE, "insufficient_evidence"
        if assessment.conflict == "unresolved":
            decision, reason = DecisionType.FLAG, "material_conflict"
        elif assessment.status == "uncertain":
            decision, reason = DecisionType.FLAG, "assessment_uncertain"
        elif assessment.status == "sufficient":
            evidence = generation_evidence(context, assessment)
            evidence_ids = tuple(document.chunk_id for document in evidence)
            started = perf_counter()
            if observe:
                observe("generation_context", evidence)
            try:
                draft = (generator or AnswerGenerator(governed=True)).generate(query, evidence)
                generation_backend = draft.model_name
            except DraftRejected as error:
                generation_backend = MODEL
                reason = "invalid_citation" if error.args == ("invalid_citation",) else "verification_uncertain"
                decision = DecisionType.REFUSE if reason == "invalid_citation" else DecisionType.FLAG
                verification = Verification(status="failed" if decision == DecisionType.REFUSE else "uncertain",
                                            reason_code=reason)
                timings["generation"] = round((perf_counter() - started) * 1000, 2)
            else:
                timings["generation"] = round((perf_counter() - started) * 1000, 2)
                started = perf_counter()
                verifier = LocalClaimVerifier()
                verification = _verify(verifier, draft, evidence_ids, assessment)
                repair = discard_unsupported(draft.answer_text, verification, assessment)
                if repair:
                    repair_attempts = 1
                    draft = replace(draft, answer_text=repair[0], cited_chunks=repair[1])
                    verification = _verify(verifier, draft, evidence_ids, assessment)
                timings["verification"] = round((perf_counter() - started) * 1000, 2)
                reason = verification.reason_code
                if verification.status == "verified":
                    decision, released = DecisionType.ANSWER, draft
                    traces = _source_traces([document for document in evidence if document.chunk_id in draft.cited_chunks])
                    try:
                        faithfulness = FaithfulnessEvaluator(allow_hosted=False).evaluate(draft, evidence)
                    except Exception:
                        pass  # Diagnostic only. The trusted release check has already passed.
                elif verification.status == "uncertain":
                    decision = DecisionType.FLAG
    # Without a local faithfulness evaluation there is no measurement to report: None, not 0.0.
    score = faithfulness.faithfulness.confidence if faithfulness is not None else None
    trust = round((0.45 * retrieval.confidence_score + 0.35 * score +
                   0.20 * faithfulness.hallucination_risk.citation_density), 4) if faithfulness is not None else None
    timings["total"] = round((perf_counter() - start) * 1000, 2)
    governance = {
        "evidence_status": assessment.status if assessment else "not_run",
        "conflict_status": assessment.conflict if assessment else "not_run",
        "verification_status": verification.status if verification else "not_run",
        "repair_attempts": repair_attempts,
        "timings_ms": timings,
        "inference_backend": generation_backend,
        "lifecycle": {
            "identity": "passed",
            "authorization": "passed" if allowed else "failed",
            "retrieval": "passed" if allowed else "unavailable",
            "assessment": ("passed" if assessment.status == "sufficient" else "failed") if assessment else "not_run",
            "conflict": ("failed" if assessment.conflict == "unresolved" else
                         "unavailable" if assessment.status == "uncertain" else "passed") if assessment else "not_run",
            "generation": ("passed" if "verification" in timings else "failed") if generation_backend else "skipped",
            "verification": ("passed" if verification.status == "verified" else "failed")
                            if "verification" in timings else "skipped",
            "release": "passed" if decision == DecisionType.ANSWER else "failed",
        },
    }
    messages = {
        DecisionType.REFUSE: "I do not have enough verified evidence to release an answer.",
        DecisionType.FLAG: "The evidence requires review before an answer can be released.",
    }
    response = RAGResponse(
        query=query, user_id=user_id, user_role=user_role, retrieval_result=retrieval,
        governance_decision=diagnostic, final_decision=decision, release_reason=reason,
        response_text=released.answer_text if released else messages[decision],
        generated_answer=released, evaluation_result=faithfulness,
        total_latency_ms=timings["total"], trust_score=trust, faithfulness_score=score,
        source_traces=traces, pipeline_stages={"release": governance},
    )
    (audit or AuditLogger()).log_rag_response(response)
    return response