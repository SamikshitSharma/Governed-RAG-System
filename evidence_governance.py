"""Conservative local coverage and source governance for authorized evidence."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from models import RetrievedDocument

Status = Literal["sufficient", "insufficient", "uncertain"]
Conflict = Literal["none", "resolved", "unresolved"]
_PERIOD = re.compile(r"\bq[1-4](?:\s+20\d{2})?\b", re.I)
_FIELD = re.compile(r"^([A-Za-z][A-Za-z0-9 /&'-]{0,75}):\s+(\S.*)$")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_NUMBER = re.compile(r"^(-?\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?:\s*([A-Za-z%]+(?:\s+per\s+\w+)?))?(?=\s*(?:\(|$))")
_UNAVAILABLE = re.compile(r"^(?:unknown|not (?:specified|available|recorded)|unavailable|tbd|pending|to be determined|under review|n/a)\b|^[-?]+$", re.I)
_PROCEDURE = re.compile(r"\b(must|shall|required|conducted|completed|submit|steps?|procedure)\b", re.I)
_POLICY_PREFIX = re.compile(
    r"^(?:(?:for|in|under)\s+(?:the\s+)?(?:current\s+)?(?:policy|procedure|standard)"
    r"|according\s+to\s+(?:the\s+)?(?:(?:stated|published|current)\s+)?"
    r"(?:policy|procedure|standard)(?:\s+facts)?)\s*,\s*",
    re.I,
)
_POLITENESS = re.compile(r"^please(?:\s*,\s*|\s+)", re.I)
_NAMED_REQUEST = re.compile(
    r"(?:what\s+(?:is|are|was|were)|(?:(?:can|could|would)\s+you\s+)?"
    r"(?:tell\s+me|give\s+me|provide|identify|state|describe|list))\s+(.{1,240}?)[?.]?",
    re.I,
)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, revalidate_instances="always")


class Passage(Contract):
    chunk_id: str
    facet: str
    text: str


class SourceRecord(Contract):
    chunk_id: str
    document_id: str
    declared_authority: str | None
    declared_version: str | None
    series: str | None
    supersedes_version: str | None
    scope: str | None
    effective_from: str | None
    effective_until: str | None
    validity: Literal["valid", "unknown", "invalid", "inactive", "superseded"]


class EvidenceAssessment(Contract):
    status: Status
    reason_code: Literal["covered", "missing_evidence", "unsupported_request", "source_metadata_uncertain", "material_conflict", "assessment_error"]
    conflict: Conflict = "none"
    required: tuple[str, ...] = ()
    covered: tuple[str, ...] = ()
    passages: tuple[Passage, ...] = ()
    sources: tuple[SourceRecord, ...] = ()
    conflict_ids: tuple[str, ...] = ()


class EvidenceAssessor(Protocol):
    def assess(self, question: str, documents: tuple[RetrievedDocument, ...]) -> EvidenceAssessment: ...


def normalize(text: str) -> str:
    return " ".join(text.split())


def _key(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return " ".join(word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word for word in words)


def scalar(text: str) -> tuple[object, ...] | None:
    literal = normalize(text).rstrip(".")
    lower = literal.lower()
    if lower in {"yes", "no", "true", "false", "enabled", "disabled", "required", "not required"}:
        return ("boolean", lower in {"yes", "true", "enabled", "required"})
    match = _NUMBER.match(literal)
    if match:
        number, unit = match.groups()
        currency = "$" if "$" in number else ""
        return ("quantity", Decimal(number.replace("$", "").replace(",", "")), currency, unit or "")
    return None


def plain_line(line: str) -> str:
    return re.sub(r"^[-*]\s+", "", normalize(line))


def field(line: str) -> tuple[str, str] | None:
    match = _FIELD.fullmatch(re.sub(r"^\d+\.\s+", "", plain_line(line)))
    return (_key(match[1]), match[2]) if match else None


def verbatim(text: str, document: RetrievedDocument) -> bool:
    needle = normalize(text)
    # Whole source lines or whole sentences preserve sign, qualifiers and negation.
    return bool(needle) and any(
        needle in {normalize(part), plain_line(part)}
        for line in document.text.splitlines()
        for part in (line, *_SENTENCE.split(line))
    )


def _source(document: RetrievedDocument, today: date) -> SourceRecord:
    metadata = document.metadata
    extra = metadata.extra

    def optional(name: str) -> str | None:
        value = extra.get(name)
        if value in (None, ""):
            return None
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Invalid source metadata.")
        return value.strip()

    validity = "unknown"
    authority = version = series = supersedes = scope = start = end = None
    try:
        authority = optional("evidence_authority")
        version = optional("governance_version")
        series = optional("evidence_series")
        supersedes = optional("supersedes_version")
        scope = optional("evidence_scope")
        start, end = optional("effective_from"), optional("effective_until")
        if any(value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in (start, end)):
            raise ValueError("Dates must use ISO calendar dates.")
        first, last = date.fromisoformat(start) if start else None, date.fromisoformat(end) if end else None
        if first and last and first >= last or supersedes and (not series or not version or supersedes == version):
            raise ValueError("Inconsistent source metadata.")
        if (first and today < first) or (last and today >= last):
            validity = "inactive"
        elif first:
            validity = "valid"
    except ValueError:
        validity = "invalid"
    return SourceRecord(
        chunk_id=document.chunk_id, document_id=metadata.doc_id, declared_authority=authority,
        declared_version=version, series=series, supersedes_version=supersedes, scope=scope,
        effective_from=start, effective_until=end, validity=validity,
    )


def _precedence(sources: dict[str, SourceRecord]) -> dict[str, SourceRecord]:
    """Only a currently valid, declared successor in the same scope may displace a version."""
    edges: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for source in sources.values():
        if source.validity == "valid" and source.scope and source.series and source.declared_version and source.supersedes_version:
            edges[(source.scope, source.series, source.declared_version)].add(source.supersedes_version)
    superseded: set[tuple[str, str, str]] = set()
    # One direct, unambiguous declaration. A source with an active successor cannot
    # settle another dispute, and cycles/longer chains are left unresolved.
    targets = {(scope, series, target) for (scope, series, _), values in edges.items() for target in values}
    for key, values in edges.items():
        if len(values) == 1 and key not in targets:
            target = (key[0], key[1], next(iter(values)))
            if target not in edges:
                superseded.add(target)
    return {
        chunk: (record.model_copy(update={"validity": "superseded"})
                if (record.scope, record.series, record.declared_version) in superseded
                and record.validity in {"valid", "unknown"} else record)
        for chunk, record in sources.items()
    }


def _request(question: str) -> tuple[tuple[str, ...], bool, bool, str | None]:
    request = _POLITENESS.sub("", question.strip(), count=1)
    policy = _POLICY_PREFIX.match(request)
    if policy:
        request = _POLITENESS.sub("", request[policy.end():], count=1)
    match = _NAMED_REQUEST.fullmatch(request)
    if not match:
        return (), False, False, None
    target = match[1].strip()
    period_match = _PERIOD.search(target)
    period = period_match[0].lower() if period_match else None
    if period_match:
        target = target[:period_match.start()] + target[period_match.end():]
    current = bool(re.search(r"\b(?:current|currently|latest)\b", target, re.I)
                   or policy and re.search(r"\bcurrent\b", policy[0], re.I))
    process = bool(re.search(r"\b(?:process|procedure)\s*$", target, re.I))
    target = re.sub(r"\b(?:current|currently|latest|the|metrics?|figures?)\b", " ", target, flags=re.I)
    target = re.sub(r"\s+(?:process|procedure)\s*$", "", target, flags=re.I)
    required = tuple(dict.fromkeys(_key(part) for part in re.split(r"\s+and\s+|,", target, flags=re.I)))
    return required if all(required) else (), process, current, period


def _passages(
    documents: tuple[RetrievedDocument, ...], sources: dict[str, SourceRecord],
    required: tuple[str, ...], process: bool, current: bool, period: str | None,
) -> list[tuple[Passage, tuple[object, ...] | None, str]]:
    grouped: dict[tuple[str, str], list[RetrievedDocument]] = defaultdict(list)
    for document in documents:
        grouped[(document.metadata.doc_id, document.metadata.version)].append(document)
    candidates = []
    for group in grouped.values():
        heading, previous = "", -2
        for document in sorted(group, key=lambda item: item.metadata.chunk_index):
            source = sources[document.chunk_id]
            index = document.metadata.chunk_index
            if index != previous + 1:
                heading = ""
            previous = index
            if source.validity in {"invalid", "inactive"} or current and source.validity == "unknown":
                heading = ""
                continue
            header = next((item.text for item in group if item.metadata.chunk_index == 0
                           and sources[item.chunk_id].validity in {"valid", "unknown"}), "")
            scope_text = source.scope if source.scope else header.splitlines()[0] if header.splitlines() else ""
            scope_period = _PERIOD.search(scope_text)
            if period and (not scope_period or not scope_period[0].lower().startswith(period)
                           or re.search(r"\b(targets?|forecasts?|projections?)\b", document.text.split("\n", 1)[0], re.I)):
                continue
            scope = source.scope or (scope_period[0].lower() if scope_period else "")
            for raw in document.text.splitlines():
                line = plain_line(raw)
                if not line or len(line) > 450 or "[Document " in line:
                    continue
                if line.startswith("#"):
                    heading = _key(line)
                    continue
                parsed = field(line)
                for facet in required:
                    match_heading = re.sub(r"^(our|company)\s+", "", heading) == re.sub(r"^(our|company)\s+", "", facet)
                    topic = _key(line)
                    if parsed and parsed[0] == facet and not process and not _UNAVAILABLE.search(parsed[1]):
                        value = scalar(parsed[1]) or ("text", normalize(parsed[1]).casefold().rstrip("."))
                        candidates.append((Passage(chunk_id=document.chunk_id, facet=facet, text=line), value, scope))
                    elif not parsed and match_heading and line.endswith((".", "!")) and len(topic.split()) >= 5:
                        candidates.append((Passage(chunk_id=document.chunk_id, facet=facet, text=line), None, scope))
                    elif process and topic.startswith(("annual " + facet + " ", facet + " ")) and _PROCEDURE.search(line) and line.endswith("."):
                        candidates.append((Passage(chunk_id=document.chunk_id, facet=facet, text=line), None, scope))
    return candidates


class LocalEvidenceAssessor:
    def __init__(self, as_of: date | None = None):
        self.as_of = as_of

    def assess(self, question: str, documents: tuple[RetrievedDocument, ...]) -> EvidenceAssessment:
        required, process, current, period = _request(question)
        if not required:
            return EvidenceAssessment(status="uncertain", reason_code="unsupported_request")
        today = self.as_of or datetime.now(timezone.utc).date()
        sources = _precedence({document.chunk_id: _source(document, today) for document in documents})
        candidates = _passages(documents, sources, required, process, current, period)
        admitted = [(claim, value, scope) for claim, value, scope in candidates if sources[claim.chunk_id].validity != "superseded"]
        groups: dict[tuple[str, str], list[tuple[Passage, tuple[object, ...]]]] = defaultdict(list)
        for claim, value, scope in admitted:
            if value is not None:
                groups[claim.facet, scope].append((claim, value))
        comparisons: dict[str, list[tuple[Passage, tuple[object, ...]]]] = defaultdict(list)
        for (facet, _), group in groups.items():
            comparisons[facet].extend(group)
        conflicts = tuple(sorted({
            claim.chunk_id for group in comparisons.values()
            if len({value for _, value in group}) > 1 for claim, _ in group
        }))
        selected = tuple(dict.fromkeys(facet for facet in required if any(item.facet == facet for item, _, _ in admitted)))
        source_records = tuple(sources.values())
        if conflicts:
            return EvidenceAssessment(status="uncertain", reason_code="material_conflict", conflict="unresolved",
                                      required=required, covered=selected, sources=source_records, conflict_ids=conflicts)
        if len(selected) != len(required):
            uncertain = any(source.validity == "invalid" or current and source.validity == "unknown" for source in source_records)
            return EvidenceAssessment(status="uncertain" if uncertain else "insufficient",
                                      reason_code="source_metadata_uncertain" if uncertain else "missing_evidence",
                                      required=required, covered=selected, sources=source_records)
        passages = tuple(next(claim for claim, _, _ in admitted if claim.facet == facet) for facet in selected)
        resolved = any(
            sources[claim.chunk_id].validity == "superseded" and value is not None and
            any(other is not None and other != value for _, other in groups.get((claim.facet, scope), []))
            for claim, value, scope in candidates
        )
        return EvidenceAssessment(status="sufficient", reason_code="covered", conflict="resolved" if resolved else "none",
                                  required=required, covered=selected, passages=passages, sources=source_records)
