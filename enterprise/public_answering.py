"""Bounded evidence interpretation for the authentic public corpus profile only.

The synthetic Alder Circuit corpus and every B0-B3 research treatment keep using
``evidence_governance.LocalEvidenceAssessor`` unchanged. This assessor is injected by
``enterprise.runtime`` only when the active catalog holds the GOV.UK public snapshot, and it returns the
same ``EvidenceAssessment`` contract, so query.py's trusted validation, the extractive generator, the
local claim verifier and the release gate are the same code paths as before.

What it adds, for authentic prose:

* Temporal applicability. A GOV.UK publication revision date is provenance, not a policy effective date.
  Retrieval no longer passes it as ``effective_from`` (see ``enterprise.retrieval``). A question that asks
  about current applicability ("current", "latest", "now", "in force", ...) is never answered from a source
  whose effective date is unknown. It is flagged, with the publication revisions shown as provenance.
* Ambiguity. A heading or definition that occurs in more than one authorized source section is not resolved
  by ranking. Unless the question names one source (its title words), the request is flagged and the
  matching authorized sections are offered for clarification.
* Bounded extraction. Long numbered paragraphs are read as whole sentences (the same sentence boundaries
  ``evidence_governance.verbatim`` accepts), headings are compared after removing articles and expanding
  acronyms that the authorized evidence itself defines, chunk-continuation fragments are skipped, and a
  sentence that introduces a list carries a bounded number of its list items.

* Partial-answer transparency. Each released answer is compared with the matched section it quotes (the
  text from the matched heading, or definition sentence, to the next heading). When any of that text is left
  out (a list longer than the extraction bounds, the sentence or length bound, text that cannot be quoted as
  whole sentences, or a section end that is not visible) the assessment records why, and ``coverage`` marks the
  answer ``partial``. ``complete`` is recorded only when every line of that scope was released and the end of
  the section is known. The release decision itself is unchanged: query.py still decides it.

Nothing here reads question-specific answers, document-specific exceptions or benchmark material.
"""
from __future__ import annotations

import re
import threading
from collections import Counter, OrderedDict, defaultdict
from dataclasses import replace
from datetime import date, datetime, timezone

from evidence_governance import (
    _SENTENCE, EvidenceAssessment, Passage, _key, _precedence, _request, _source, normalize, plain_line, verbatim,
)
from models import RetrievedDocument

STOP = frozenset({"the", "a", "an", "of", "for", "to", "in", "on", "our", "company", "its", "their", "s", "and"})
# Temporal applicability markers beyond the "current/currently/latest" that evidence_governance already parses.
_TEMPORAL_EXTRA = re.compile(r"\s*\b(?:right\s+now|now|today|presently|at\s+present|in\s+force|as\s+of\s+today|"
                             r"this\s+year|still\s+(?:in\s+effect|applicable|valid)|"
                             r"(?:in|as\s+of|during|since|before|after|from|until)\s+(?:19|20)\d{2})\b", re.I)
_TEMPORAL_ANY = re.compile(r"\b(?:current|currently|latest)\b", re.I)
_ACRONYM = re.compile(r"\(([A-Z][A-Za-z]{1,9})\)")
_HEADING_ACRONYM = re.compile(r"\s*\([A-Z][A-Za-z]{1,9}\)")
_DEFINITION = re.compile(r"^(?:The\s+|An?\s+)?(.{2,90}?)\s+(?:is|are)\s+\S", re.I)
_TERMINAL = re.compile(r"[.!?](?:\[footnote \d+\])?$")
_PARAGRAPH_NUMBER = re.compile(r"^\(?\d{1,3}[.)]$")
_ENUMERATED = re.compile(r"^(?:[ivx]{1,5}\.|\(?[a-z]\)|\(?[ivx]{1,5}\))\s")
MAX_SENTENCES, MAX_CHARS, MAX_ITEMS, MAX_LIST_CHARS, MAX_LINE = 3, 900, 10, 1500, 450
MAX_CANDIDATES_SHOWN = 10
MAX_COVERAGE_SOURCES = 8  # authorized chunks of the matched section offered for reading in full
KINDS = ("exact", "qualified")  # an exact heading match outranks a heading qualified by the publication title


def natural(label: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", label)]


def tokens(text: str) -> Counter:
    return Counter(word for word in _key(text).split() if word not in STOP)


def source_label(document: RetrievedDocument) -> str:
    title = document.metadata.title or document.metadata.source_file
    return re.sub(r"\s+\(part \d+ of \d+\)$", "", title)


def acronyms(texts) -> dict[str, tuple[str, ...]]:
    """Acronyms defined in authorized text, e.g. 'senior officer responsible (SOR)'. Conflicts are dropped."""
    found: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    for text in texts:
        for match in _ACRONYM.finditer(text):
            short = match[1]
            capitals = [c for c in short if c.isupper()]
            if len(capitals) < 2:
                continue
            words = re.findall(r"[A-Za-z][A-Za-z'’-]*", text[max(0, match.start() - 160):match.start()])
            content = [w for w in words if w.lower() not in STOP]
            expansion = content[-len(capitals):]
            if len(expansion) == len(capitals) and all(w[0].lower() == c.lower() for w, c in zip(expansion, capitals)):
                found[short.lower()].add(tuple(_key(" ".join(expansion)).split()))
    return {short: next(iter(values)) for short, values in found.items() if len(values) == 1}


def expand(counter: Counter, table: dict[str, tuple[str, ...]]) -> Counter:
    result = Counter()
    for word, count in counter.items():
        for part in table.get(word, (word,)):
            result[part] += count
    return result


def heading_tokens(line: str, table) -> Counter:
    return expand(tokens(_HEADING_ACRONYM.sub("", line.lstrip("#").strip())), table)


def match(facet: Counter, topic: Counter, title: str, title_words: frozenset | None = None) -> str | None:
    """'exact' when the topic equals the facet; 'qualified' when the extra facet words name the source."""
    if not topic or not facet:
        return None
    if facet == topic:
        return "exact"
    if not topic.keys() <= facet.keys():
        return None
    extra = facet - topic
    words = title_words if title_words is not None else frozenset(tokens(title))
    if not topic - facet and extra and set(extra) <= words:
        return "qualified"
    return None


def bullet(raw: str) -> bool:
    """A list line: '-'/'*' bullets or lower-case roman/letter enumerations such as 'ii.' or '(b)'."""
    line = raw.lstrip()
    return line.startswith(("-", "*")) or bool(_ENUMERATED.match(line))


def usable(sentence: str, list_item: bool = False) -> bool:
    text = normalize(sentence)
    if not text or len(text) > MAX_LINE or "[Document " in text or text.count("(") != text.count(")"):
        return False
    if list_item:
        return bool(text.split())  # a whole list line, quoted in full
    return (len(text.split()) >= 5 and (text[0].isupper() or text[0].isdigit() or text[0] in "\"“‘'")
            and bool(_TERMINAL.search(text) or text.endswith(":")))


class _Section:
    """One source section's lines in reading order, with chunk boundaries kept for citation."""

    def __init__(self, document: RetrievedDocument, heading: str | None, table):
        self.first = document
        self.heading = heading
        self.topic = heading_tokens(heading, table) if heading else Counter()
        self.lines: list[tuple[RetrievedDocument, str, bool]] = []  # (chunk, raw line, continuation fragment)
        self.closed = False  # True when the next heading was seen, so the section's text is known to end here
        # True when the authorized view shows that the chunk after this section's last visible chunk opens with a
        # heading. Used only to establish answer completeness; list release still relies on ``closed``.
        self.next_opens = False
        self.label = source_label(document)
        self.title_words = frozenset(tokens(self.label))

    def matches(self, facet: Counter) -> str | None:
        return match(facet, self.topic, self.label, self.title_words) if self.heading else None


def ends_complete(line: str) -> bool:
    return line.startswith("#") or bool(_TERMINAL.search(line) or line.endswith((":", ";")))


def opens(documents) -> dict:
    """Whether each chunk's first line is a heading, so the section before it is known to end at the boundary."""
    result = {}
    for document in documents:
        lines = [plain_line(raw) for raw in document.text.splitlines() if plain_line(raw)]
        meta = document.metadata
        result[(meta.doc_id, meta.version, meta.chunk_index)] = bool(lines) and lines[0].startswith("#")
    return result


def tails(documents) -> dict:
    """Whether each chunk's last line ends a sentence, so a later chunk read without it knows if it starts mid-way."""
    result = {}
    for document in documents:
        lines = [plain_line(raw) for raw in document.text.splitlines() if plain_line(raw)]
        meta = document.metadata
        result[(meta.doc_id, meta.version, meta.chunk_index)] = ends_complete(lines[-1]) if lines else True
    return result


def sections(documents, table, ends: dict | None = None, starts: dict | None = None) -> list[_Section]:
    """Group chunks into heading-delimited sections. A line that continues a sentence from the previous chunk is
    marked as a fragment; when that chunk is absent, ``ends`` (from the caller's full authorized view) decides.
    ``starts`` (also from the authorized view) records which chunks open with a heading."""
    ends, starts = ends or {}, starts or {}
    grouped = defaultdict(list)
    for document in documents:
        grouped[(document.metadata.doc_id, document.metadata.version)].append(document)
    result = []
    for key, group in grouped.items():
        current, previous, complete = None, -2, True
        for document in sorted(group, key=lambda item: item.metadata.chunk_index):
            index = document.metadata.chunk_index
            if index != previous + 1:
                if current is not None:
                    current.next_opens = starts.get((*key, previous + 1), False)
                meta = document.metadata
                current, complete = None, ends.get((meta.doc_id, meta.version, index - 1), True)
            previous = index
            first = True
            for raw in document.text.splitlines():
                line = plain_line(raw)
                if not line:
                    continue
                if line.startswith("#"):
                    if current is not None:
                        current.closed = True
                    current = _Section(document, line, table)
                    result.append(current)
                    complete, first = True, False
                    continue
                if current is None:
                    current = _Section(document, None, table)
                    result.append(current)
                current.lines.append((document, raw, first and not complete))
                first = False
                complete = ends_complete(line)
        if current is not None:
            current.next_opens = starts.get((*key, previous + 1), False)
    return result


def extract(section: _Section, start: int = 0, last: dict | None = None) -> list[Passage]:
    """Whole sentences in reading order from ``start``; see ``read``."""
    return read(section, start, last)[0]


def read(section: _Section, start: int = 0, last: dict | None = None) -> tuple[list[Passage], list[dict]]:
    """Whole sentences in reading order from ``start``, at most three sentences or ~900 characters, plus a bounded
    list when a sentence introduces one. It stops at the first sentence that cannot be quoted whole, so a
    qualifier is never cut from the sentence it belongs to and nothing after a gap is stitched on.

    The second value lists what the released passages leave out of the whole matched section, from its heading
    (or its known start) to the next heading, including substantive text before ``start`` that a caller skipped
    to reach a definition. It is empty only when every substantive line of the section was released and both the
    section's start and its end are known. The passages are exactly those released before omissions were recorded.
    """
    passages: list[Passage] = []
    notes: list[dict] = []
    lines, total, skipped, leading = section.lines, 0, 0, False

    def done():
        if passages and leading:
            notes.insert(0, {"reason": "unquotable_text"})
        if passages:
            before = _preceding(section, start)
            if before:
                notes.insert(0, before)
        return passages, notes if passages else []

    for position in range(start, len(lines)):
        document, raw, fragment = lines[position]
        if fragment or bullet(raw):
            if passages:
                notes.append({"reason": "unquotable_text" if fragment else "list_not_released"})
                return done()
            skipped += 1
            leading = True
            if skipped >= 3:
                return done()
            continue
        parts = _SENTENCE.split(raw)
        for index, part in enumerate(parts):
            text = normalize(part)
            if _PARAGRAPH_NUMBER.fullmatch(text):
                continue
            if not usable(text) or not verbatim(text, document):
                if passages:
                    notes.append({"reason": "unquotable_text"})
                    return done()
                leading = True
                break
            passages.append(Passage(chunk_id=document.chunk_id, facet="", text=text))
            total += len(text)
            if text.endswith(":"):
                # A list is released only when it is complete and within bounds; a partial list would misstate
                # what the source requires, so the introducing sentence is withdrawn instead.
                items, info = _list(section, position, last or {})
                passages.pop()
                if items:
                    passages.append(Passage(chunk_id=document.chunk_id, facet="", text=text))
                    passages.extend(items)
                    if info["end"] < len(lines):
                        notes.append({"reason": "section_continues"})
                    elif not _bounded(section, last):
                        notes.append({"reason": "section_not_fully_visible"})
                else:
                    notes.append({"reason": info["reason"], "list_items": info["count"],
                                  "list_items_counted_to_end": info["counted"]})
                    if info["end"] < len(lines):
                        notes.append({"reason": "section_continues"})
                return done()
            if len(passages) >= MAX_SENTENCES or total >= MAX_CHARS:
                rest = any(normalize(other) and not _PARAGRAPH_NUMBER.fullmatch(normalize(other))
                           for other in parts[index + 1:])
                if rest or position + 1 < len(lines):
                    notes.append({"reason": "length_bound"})
                elif not _bounded(section, last):
                    notes.append({"reason": "section_not_fully_visible"})
                return done()
        if not passages:
            skipped += 1
            if skipped >= 3:
                return done()
    if not _bounded(section, last):
        notes.append({"reason": "section_not_fully_visible"})
    return done()


def substantive(raw: str) -> bool:
    """Whether a source line carries content: anything beyond a bare paragraph number or formatting marks."""
    words = [word for word in normalize(plain_line(raw)).split() if not _PARAGRAPH_NUMBER.fullmatch(word)]
    return any(character.isalnum() for word in words for character in word)


def _preceding(section: _Section, start: int) -> dict | None:
    """What a read from ``start`` leaves out before it: unknown text when the section's start is not visible,
    otherwise any substantive line before ``start``. None when nothing of substance precedes the read."""
    if section.heading is None and section.first.metadata.chunk_index != 0:
        # The section began in a chunk that is not in view, so earlier text may exist.
        return {"reason": "section_not_fully_visible"}
    if any(substantive(raw) for _, raw, _ in section.lines[:start]):
        return {"reason": "preceding_text"}
    return None


def _bounded(section: _Section, last: dict | None) -> bool:
    """Whether the section is known to end after its last visible line."""
    if section.closed or section.next_opens:
        return True
    if not section.lines:
        return False
    meta = section.lines[-1][0].metadata
    return (last or {}).get((meta.doc_id, meta.version)) == meta.chunk_index


def _list(section: _Section, position: int, last: dict) -> tuple[list[Passage] | None, dict]:
    """The list after ``position`` when it is complete and within bounds, else None.

    The second value says where the list ends, how many items are visible, and, when it is withheld, why. Items
    are still counted after a bound is exceeded so the omission can be described; nothing more is released.
    """
    items, chars, count, failure = [], 0, 0, None
    end, counted = len(section.lines), False
    for offset, (item_document, item_raw, _) in enumerate(section.lines[position + 1:]):
        if not bullet(item_raw):
            end, counted = position + 1 + offset, True
            break
        count += 1
        if failure:
            continue
        item = plain_line(item_raw)
        chars += len(item)
        if len(items) >= MAX_ITEMS or chars > MAX_LIST_CHARS:
            failure = "list_exceeds_bounds"
        elif not usable(item, True) or not verbatim(item, item_document):
            failure = "list_not_quotable"
        else:
            items.append(Passage(chunk_id=item_document.chunk_id, facet="", text=item))
    if not counted:
        meta = section.lines[-1][0].metadata
        counted = section.closed or last.get((meta.doc_id, meta.version)) == meta.chunk_index
    info = {"end": end, "count": count, "counted": bool(counted)}
    if failure:
        return None, info | {"reason": failure}
    if not items:  # the sentence introduces no bullet list it can be quoted with, so it is withheld
        return None, info | {"reason": "unquotable_text"}
    if end < len(section.lines) or counted:
        return items, info
    return None, info | {"reason": "list_end_not_visible"}


def definitions(sections_, facet: Counter, table, last=None) -> list[tuple[str, _Section, list[Passage], list[dict]]]:
    found = []
    for section in sections_:
        for position, (document, raw, fragment) in enumerate(section.lines):
            if fragment or bullet(raw):
                continue
            first = normalize(_SENTENCE.split(raw)[0])
            if _PARAGRAPH_NUMBER.fullmatch(first) and len(_SENTENCE.split(raw)) > 1:
                first = normalize(_SENTENCE.split(raw)[1])
            subject = _DEFINITION.match(first)
            if not subject:
                continue
            kind = match(facet, expand(tokens(_HEADING_ACRONYM.sub("", subject[1])), table), source_label(document))
            if kind:
                passages, notes = read(section, position, last)
                if passages and normalize(passages[0].text) == first:
                    found.append((kind, section, passages, notes))
    return found


class PublicCorpusAssessor:
    """EvidenceAssessor for the public corpus.

    ``authorized`` is the caller's permitted view (built by trusted runtime code from the role-filtered index). It
    is used to recognise repeated headings, to read acronym definitions, and by ``locate`` to add the one section
    whose heading uniquely matches the request. Everything returned is already permitted for the caller, and
    query.py re-checks authorization of the whole context before assessment.
    """

    def __init__(self, authorized: list[RetrievedDocument] | None = None, as_of: date | None = None):
        self.authorized = authorized or []
        self.as_of = as_of
        self.applicability: dict | None = None
        self.clarification: dict | None = None
        self.coverage: dict | None = None
        self.released: list[str] = []
        self._table, self._ends, self._headed, self._starts = _structure(self.authorized)
        self._matches: dict = {}

    def _authorized_sections(self) -> list[_Section]:
        return self._headed

    def _corpus_matches(self, facet: Counter, kind: str) -> list[_Section]:
        key = (tuple(sorted(facet.items())), kind)
        if key not in self._matches:
            self._matches[key] = [section for section in self._authorized_sections() if section.matches(facet) == kind]
        return self._matches[key]

    def locate(self, question: str) -> list[RetrievedDocument]:
        """Chunks of the single authorized section whose heading matches each requested topic, if exactly one does.

        Lexical ranking can miss a section whose heading is the question's topic (for example when the question
        spells out an acronym the heading uses). Ambiguous topics add nothing here; ``assess`` reports them.
        """
        required = _request(_TEMPORAL_EXTRA.sub("", question))[0]
        found: dict[str, RetrievedDocument] = {}
        for facet_key in required:
            facet = expand(tokens(facet_key), self._table)
            for kind in KINDS:
                hits = self._corpus_matches(facet, kind)
                if hits:
                    break
            if len({source_label(section.first) for section in hits}) == 1:
                for section in hits:
                    for document in (section.first, *(line[0] for line in section.lines)):
                        found.setdefault(document.chunk_id, document)
        return list(found.values())

    def _heading(self, facet: Counter, found: list[_Section], last: dict):
        """Match the topic against section headings. Any repetition of the matching heading in the caller's
        authorized view (retrieved or not) makes the request ambiguous unless every match states the same text."""
        corpus = {kind: self._corpus_matches(facet, kind) for kind in KINDS} if self.authorized else {}
        context = {kind: [section for section in found if section.matches(facet) == kind] for kind in KINDS}
        kind = next((kind for kind in KINDS if corpus.get(kind) or context[kind]), None)
        if kind is None:
            return None
        hits = context[kind]
        labels = {source_label(section.first) for section in (*hits, *corpus.get(kind, ()))}
        extracted = [(section, *read(section, 0, last)) for section in hits]
        texts = {tuple(p.text for p in passages) for _, passages, _ in extracted}
        shown = {source_label(section.first) for section in hits}
        if len(labels) > 1 and not (labels == shown and len(texts) == 1 and () not in texts):
            return "ambiguous", sorted(labels, key=natural), [section.first for section in hits]
        chosen = next((item for item in extracted if item[1]), None)
        return ("answer", chosen[1], chosen[2], chosen[0]) if chosen else None

    @staticmethod
    def _definition(facet: Counter, found: list[_Section], table, last: dict):
        """'X is ...' sentences, used only when no heading matches. Different definitions are ambiguous."""
        candidates = definitions(found, facet, table, last)
        if not candidates:
            return None
        kind = next(kind for kind in KINDS if any(k == kind for k, _, _, _ in candidates))
        candidates = [item for item in candidates if item[0] == kind]
        labels = {source_label(section.first) for _, section, _, _ in candidates}
        if len(labels) > 1 and len({tuple(p.text for p in passages) for _, _, passages, _ in candidates}) > 1:
            return "ambiguous", sorted(labels, key=natural), [section.first for _, section, _, _ in candidates]
        _, section, passages, notes = candidates[0]
        return "answer", passages, notes, section

    def assess(self, question: str, documents: tuple[RetrievedDocument, ...]) -> EvidenceAssessment:
        self.applicability = self.clarification = self.coverage = None
        self.released = []
        required, _process, _current, period = _request(_TEMPORAL_EXTRA.sub("", question))
        temporal = bool(_TEMPORAL_EXTRA.search(question) or _TEMPORAL_ANY.search(question) or period)
        if not required:
            return EvidenceAssessment(status="uncertain", reason_code="unsupported_request")
        today = self.as_of or datetime.now(timezone.utc).date()
        neutral = tuple(_neutral(document) for document in documents)
        records = _precedence({document.chunk_id: _source(document, today) for document in neutral})
        eligible = [document for document in neutral if records[document.chunk_id].validity in {"valid", "unknown"}]
        table = self._table if self.authorized else acronyms(document.text for document in neutral)
        found = sections(eligible, table, self._ends, self._starts if self.authorized else opens(neutral))
        last = _lengths(self.authorized or neutral)
        chosen: list[Passage] = []
        relied: list[RetrievedDocument] = []
        scopes: list[dict] = []
        for facet_key in required:
            facet = expand(tokens(facet_key), table)
            outcome = self._heading(facet, found, last) or self._definition(facet, found, table, last)
            if outcome is None:
                continue
            if outcome[0] == "ambiguous":
                labels = outcome[1]
                self.clarification = {
                    "kind": "ambiguous_request",
                    "message": ("More than one authorized source section matches this request, and the evidence "
                                "does not show which one is meant. Name the publication or section."),
                    "candidates": labels[:MAX_CANDIDATES_SHOWN],
                    "more": max(0, len(labels) - MAX_CANDIDATES_SHOWN),
                }
                if temporal:
                    self.applicability = _temporal(_revisions(outcome[2]))
                return EvidenceAssessment(status="uncertain",
                                          reason_code="source_metadata_uncertain" if temporal else "unsupported_request",
                                          required=required, sources=tuple(records.values()))
            passages = outcome[1]
            scopes.append(self._scope(facet_key, outcome[3], outcome[2]))
            chosen.extend(passage.model_copy(update={"facet": facet_key}) for passage in passages)
            relied.extend(document for document in neutral if document.chunk_id in {p.chunk_id for p in passages})
        covered = tuple(dict.fromkeys(p.facet for p in chosen))
        revisions = _revisions(relied)
        if temporal and covered and any(records[d.chunk_id].validity != "valid" for d in relied):
            self.applicability = _temporal(revisions)
            return EvidenceAssessment(status="uncertain", reason_code="source_metadata_uncertain",
                                      required=required, covered=covered, sources=tuple(records.values()))
        if len(covered) != len(required):
            return EvidenceAssessment(status="insufficient", reason_code="missing_evidence",
                                      required=required, covered=covered, sources=tuple(records.values()))
        if any(records[d.chunk_id].validity != "valid" for d in relied):
            self.applicability = {
                "kind": "publication_statement",
                "message": ("This answer reports what the cited publication states. No effective date is "
                            "recorded for it, so whether it applies today is not established."),
                "sources": revisions,
            }
        unique = tuple(dict.fromkeys(chosen))
        self.coverage, self.released = coverage(scopes), [passage.text for passage in unique]
        return EvidenceAssessment(status="sufficient", reason_code="covered", required=required, covered=covered,
                                  passages=unique, sources=tuple(records.values()))

    def _scope(self, facet: str, section: _Section, notes: list[dict]) -> dict:
        """The matched section, what the answer left out of it, and its authorized chunks for reading in full."""
        chunks = [section.first, *(line[0] for line in section.lines)]
        for whole in self._headed:  # the same section in the caller's authorized view, including unretrieved chunks
            if section.heading and whole.heading == section.heading and whole.first.chunk_id == section.first.chunk_id:
                chunks = [whole.first, *(line[0] for line in whole.lines)]
                break
        ordered = list(dict.fromkeys(document.chunk_id for document in chunks))
        titles = {document.chunk_id: source_label(document) for document in chunks}
        return {"facet": facet, "section": section.label, "omissions": notes,
                "chunks": [{"chunk_id": key, "title": titles[key]} for key in ordered]}


_CACHE: OrderedDict = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _structure(authorized: list[RetrievedDocument]):
    """Acronyms, chunk endings, headed sections and heading-opened chunks of an authorized view, reused across
    requests.

    The key covers every chunk's identifier, version, title and text, so any upload, replacement, reclassification
    or deletion, or a different role's view, produces a different key. (Catalog chunk identifiers already name
    immutable versions; the text and title are included so the cache never depends on that convention.)
    """
    key = tuple(sorted((document.chunk_id, document.metadata.version, document.metadata.title or "",
                        document.metadata.chunk_index, hash(document.text)) for document in authorized))
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    table = acronyms(document.text for document in authorized)
    ends, starts = tails(authorized), opens(authorized)
    headed = [section for section in sections(authorized, table, ends, starts) if section.heading]
    with _CACHE_LOCK:
        _CACHE[key] = (table, ends, headed, starts)
        while len(_CACHE) > 8:
            _CACHE.popitem(last=False)
    return table, ends, headed, starts


def _neutral(document: RetrievedDocument) -> RetrievedDocument:
    """Defence in depth: never treat a recorded publication revision as an effective date."""
    extra = document.metadata.extra
    if extra.get("date_basis") == "publication_revision" and extra.get("effective_from"):
        extra = {**extra, "effective_from": None, "effective_until": None}
        return replace(document, metadata=replace(document.metadata, extra=extra))
    return document


def _lengths(documents) -> dict:
    """Final chunk index of each visible record version, to tell a complete list from a cut-off one."""
    last: dict = {}
    for document in documents:
        key = (document.metadata.doc_id, document.metadata.version)
        last[key] = max(last.get(key, -1), document.metadata.chunk_index)
    return last


def _temporal(revisions: list[dict]) -> dict:
    return {
        "kind": "temporal_applicability_unestablished",
        "message": ("No effective date is recorded for the matching source. The date shown is the publisher's "
                    "revision date, which is provenance, not evidence that the policy applies now or applied at "
                    "the time asked about, so no time-specific answer is released. Ask without the time "
                    "qualifier to see what the publication states."),
        "sources": revisions,
    }


def _revisions(documents) -> list[dict]:
    seen = {}
    for document in documents:
        seen.setdefault(source_label(document), document.metadata.extra.get("publication_revision"))
    return [{"title": title, "publication_revision": revision} for title, revision in seen.items()]


# Plain-language explanations of each omission reason. They describe the answer, never the omitted text.
OMISSION_MESSAGES = {
    "list_exceeds_bounds": "The section continues with a list of {items} items, which is longer than this service "
                           "releases in one answer. That list is not included.",
    "list_not_quotable": "The section continues with a list that could not be quoted item by item, so it is not "
                         "included.",
    "list_end_not_visible": "The section continues with a list of {items} items whose end was not in the "
                            "evidence available to this answer, so it is not included.",
    "list_not_released": "The section contains list items that are not included in this answer.",
    "preceding_text": "The section has text before the passage shown that is not included in this answer.",
    "length_bound": "The section continues beyond the length this service releases in one answer.",
    "section_continues": "The section continues after the text shown.",
    "section_not_fully_visible": "Part of the section was not in the evidence available to this answer.",
    "unquotable_text": "Part of the section could not be quoted as whole sentences and is not included.",
    "claims_removed_by_verification": "Statements that could not be verified were removed from this answer.",
}
PARTIAL_MESSAGE = ("Partial answer. The statements shown are supported by the cited source, but they do not include "
                   "everything the matched section says, so they should not be read as its complete content or as a "
                   "complete list of requirements. Read the full section to see what is omitted.")
COMPLETE_MESSAGE = "This answer includes the whole text of the matched section."


def describe(omission: dict) -> str:
    items = omission.get("list_items") or 0
    count = f"{items}" if omission.get("list_items_counted_to_end") else f"at least {items}"
    return OMISSION_MESSAGES[omission["reason"]].format(items=count)


def coverage(scopes: list[dict]) -> dict:
    """Machine-readable completeness of a sufficient assessment: 'complete' or 'partial', with reasons."""
    omissions, sources = [], []
    for scope in scopes:
        for note in scope["omissions"]:
            entry = {"facet": scope["facet"], "section": scope["section"], **note}
            entry["message"] = describe(entry)
            if entry not in omissions:
                omissions.append(entry)
        if scope["omissions"]:
            sources.extend(chunk for chunk in scope["chunks"] if chunk not in sources)
    partial = bool(omissions) or not scopes
    return {"status": "partial" if partial else "complete", "basis": "matched_section",
            "message": PARTIAL_MESSAGE if partial else COMPLETE_MESSAGE, "omissions": omissions,
            "sources": sources[:MAX_COVERAGE_SOURCES], "more_sources": max(0, len(sources) - MAX_COVERAGE_SOURCES)}
