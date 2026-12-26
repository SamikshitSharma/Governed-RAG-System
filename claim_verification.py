"""Verify attributed extracts and optionally repair a draft by deletion only."""
from __future__ import annotations

import re
from typing import Literal, Protocol

from evidence_governance import Contract, EvidenceAssessment, field, normalize, scalar

INTRO = "Based on the retrieved evidence:"
_BULLET = re.compile(r"^- (.+) \[Document ([1-9]\d{0,4})\]$")
_NEGATION = re.compile(r"\b(not|no|never)\b", re.I)


class Claim(Contract):
    position: int
    text: str
    chunk_id: str | None
    status: Literal["supported", "contradicted", "unestablished", "uncertain"]
    facet: str | None = None


class Verification(Contract):
    status: Literal["verified", "failed", "uncertain"]
    reason_code: Literal["grounded_answer", "invalid_citation", "unsupported_claim", "contradicted_claim", "claim_coverage_missing", "verification_uncertain"]
    claims: tuple[Claim, ...] = ()


class ClaimVerifier(Protocol):
    def verify(self, answer: str, citations: list[str], evidence_ids: tuple[str, ...],
               assessment: EvidenceAssessment) -> Verification: ...


def _contradicts(proposal: str, source: str) -> bool:
    proposed_field, source_field = field(proposal), field(source)
    if proposed_field and source_field and proposed_field[0] == source_field[0]:
        expected, actual = scalar(source_field[1]), scalar(proposed_field[1])
        if expected is not None and actual is not None and expected != actual:
            return True
    proposed_plain = normalize(_NEGATION.sub("", proposal)).casefold()
    source_plain = normalize(_NEGATION.sub("", source)).casefold()
    return proposed_plain == source_plain and bool(_NEGATION.search(proposal)) != bool(_NEGATION.search(source))


def _uncertain_quantity(proposal: str, source: str) -> bool:
    actual, expected = field(proposal), field(source)
    return bool(
        actual and expected and actual[0] == expected[0]
        and scalar(expected[1]) is not None and scalar(actual[1]) is None
        and re.search(r"\b(about|approximately|around|several|somewhere|between)\b|[~≈]", actual[1], re.I)
    )


class LocalClaimVerifier:
    def verify(self, answer: str, citations: list[str], evidence_ids: tuple[str, ...],
               assessment: EvidenceAssessment) -> Verification:
        if not isinstance(answer, str) or not isinstance(citations, list):
            return Verification(status="uncertain", reason_code="verification_uncertain")
        if any(not isinstance(item, str) or item not in evidence_ids for item in citations):
            return Verification(status="failed", reason_code="invalid_citation")
        lines = answer.splitlines()
        if not lines or lines[0] != INTRO or len(lines) < 2 or len(lines) > 20:
            return Verification(status="failed", reason_code="unsupported_claim")
        claims = []
        used = set()
        for position, line in enumerate(lines[1:]):
            match = _BULLET.fullmatch(line)
            if not match or "[Document " in match[1]:
                return Verification(status="failed", reason_code="invalid_citation")
            number = int(match[2])
            if number > len(evidence_ids):
                return Verification(status="failed", reason_code="invalid_citation")
            chunk_id = evidence_ids[number - 1]
            used.add(chunk_id)
            text = normalize(match[1])
            comparable = [passage for passage in assessment.passages if passage.chunk_id == chunk_id]
            supported = next((passage for passage in comparable if normalize(passage.text) == text), None)
            status = ("supported" if supported else "contradicted"
                      if any(_contradicts(text, passage.text) for passage in comparable) else "uncertain"
                      if any(_uncertain_quantity(text, passage.text) for passage in comparable) else "unestablished")
            claims.append(Claim(position=position, text=text, chunk_id=chunk_id, status=status,
                                facet=supported.facet if supported else None))
        records = tuple(claims)
        if used != set(citations):
            return Verification(status="failed", reason_code="invalid_citation")
        if any(claim.status == "contradicted" for claim in records):
            return Verification(status="failed", reason_code="contradicted_claim", claims=records)
        if any(claim.status == "uncertain" for claim in records):
            return Verification(status="uncertain", reason_code="verification_uncertain", claims=records)
        if any(claim.status != "supported" for claim in records):
            return Verification(status="failed", reason_code="unsupported_claim", claims=records)
        if {claim.facet for claim in records} != set(assessment.required):
            return Verification(status="failed", reason_code="claim_coverage_missing", claims=records)
        return Verification(status="verified", reason_code="grounded_answer", claims=records)


def discard_unsupported(answer: str, verification: Verification, assessment: EvidenceAssessment) -> tuple[str, list[str]] | None:
    if verification.reason_code != "unsupported_claim" or not isinstance(answer, str):
        return None
    supported = [claim for claim in verification.claims if claim.status == "supported"]
    if not supported or {claim.facet for claim in supported} != set(assessment.required):
        return None
    lines = answer.splitlines()
    if len(lines) > 20 or any(not 0 <= claim.position < len(lines) - 1 for claim in supported):
        return None
    return (
        "\n".join([INTRO, *(lines[claim.position + 1] for claim in supported)]),
        list(dict.fromkeys(claim.chunk_id for claim in supported if claim.chunk_id)),
    )