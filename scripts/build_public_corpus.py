"""Retrieve and normalise the authentic public demonstration corpus (UK Government Functional Standards).

Usage:
    python scripts/build_public_corpus.py fetch RAW_DIR        # network: GOV.UK Content API + rendered pages
    python scripts/build_public_corpus.py build RAW_DIR OUTPUT  # offline: deterministic normalisation

Every source is Crown copyright, published on GOV.UK and licensed under the Open Government Licence v3.0;
the licence statement is captured from each rendered page at retrieval time. The wording of each document is
preserved. Only presentation is normalised: HTML headings become "# " lines (their clause numbers move to the
section reference), list items become "- " lines, table rows become " | "-joined lines, and images are omitted.
The access classes assigned below are a SIMULATED demonstration overlay over public documents; they are not the
publisher's permission model.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

CORPUS_ID = "ukgov-functional-standards-public-v1"
PUBLISHER = "UK Government (GOV.UK; Government Functional Standards), Crown copyright"
LICENCE = "Open Government Licence v3.0"
LICENCE_URL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
AGENT = "governed-rag-public-corpus-builder/1.0"
ROOT = "/government/publications/"
GRANTS = ROOT + "government-functional-standard-govs-015-grants/"

# key, short title, simulated access class, parent publication path, HTML publication path
SOURCES = [
    ("guide-functional-standards", "Guide to functional standards", "public",
     ROOT + "guide-to-functional-standards", ROOT + "guide-to-functional-standards/guide-to-functional-standards"),
    ("govs-003-people", "GovS 003 People", "employee",
     ROOT + "government-functional-standard-govs-003-human-resources", None),
    ("govs-005-digital", "GovS 005 Digital", "engineering",
     ROOT + "government-functional-standard-govs-005-digital", None),
    ("govs-008-commercial", "GovS 008 Commercial", "management",
     ROOT + "government-functional-standard-govs-008-commercial-and-commercial-continuous-improvement-assessment-framework",
     None),
    ("govs-009-internal-audit", "GovS 009 Internal Audit", "legal",
     ROOT + "government-functional-standard-govs-009-internal-audit", None),
    ("govs-010-analysis", "GovS 010 Analysis", "employee",
     ROOT + "government-analysis-functional-standard--2", None),
    ("govs-011-communication", "GovS 011 Communication", "public",
     ROOT + "government-functional-standard-govs-011-communication", None),
    ("govs-014-debt", "GovS 014 Debt", "management",
     ROOT + "government-functional-standard-govs-014-debt", None),
    ("grants-general-guidance", "Grants: Guidance for General Grants", "public", GRANTS[:-1], GRANTS + "guidance-for-general-grants-html"),
    ("grants-mr01-senior-officer", "Grants MR1: Senior Officer Responsible", "management", GRANTS[:-1], GRANTS + "1-senior-officer-responsible-for-a-grant-html"),
    ("grants-mr02-governance", "Grants MR2: Governance, Approvals and Data Capture", "management", GRANTS[:-1], GRANTS + "2-governance-approvals-data-capture-html"),
    ("grants-mr03-cgap", "Grants MR3: Complex Grants Advice Panel", "management", GRANTS[:-1], GRANTS + "3-complex-grants-advice-panel-cgap-html"),
    ("grants-mr04-business-case", "Grants MR4: Business Case Development", "management", GRANTS[:-1], GRANTS + "4-business-case-development-html"),
    ("grants-mr05-competition", "Grants MR5: Competition for Funding", "management", GRANTS[:-1], GRANTS + "5-competition-for-funding-html"),
    ("grants-mr06-agreements", "Grants MR6: Grant Agreements", "management", GRANTS[:-1], GRANTS + "6-grant-agreements-html"),
    ("grants-mr07-risk-assurance", "Grants MR7: Risk, Controls and Assurance", "legal", GRANTS[:-1], GRANTS + "7-risk-controls-and-assurance-html"),
    ("grants-mr08-performance", "Grants MR8: Performance and Monitoring", "management", GRANTS[:-1], GRANTS + "8-performance-and-monitoring-html"),
    ("grants-mr09-annual-review", "Grants MR9: Annual Review and Reconciliation", "management", GRANTS[:-1], GRANTS + "9-annual-review-and-reconciliation-html"),
    ("grants-mr10-training", "Grants MR10: Training", "management", GRANTS[:-1], GRANTS + "10-training-html"),
]
# Retrieved but excluded from the published snapshot: GovS 004 Property (157 chunks) would take the active
# catalog past its 1,024-chunk capacity, which is a security/capacity control this corpus does not change.
EXCLUDED = {"govs-004-property": "active-catalog capacity (MAX_ACTIVE_CHUNKS=1024)"}
CATEGORY = {"public": "public guidance", "employee": "workforce and estate", "engineering": "digital and technology",
            "management": "commercial, finance and grants", "legal": "assurance and audit"}
CHUNK_BYTES = 1400
RECORD_CHUNKS = 20
RECORD_BYTES = 23 * 1024


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=60) as response:
        if response.status != 200:
            raise RuntimeError(f"{url}: HTTP {response.status}")
        return response.read()


def slug(path: str) -> str:
    return path.strip("/").replace("/", "__")


def fetch(raw: Path) -> None:
    raw.mkdir(parents=True, exist_ok=False)
    receipts, parents = [], {}
    for key, _, _, parent, page in SOURCES:
        if parent not in parents:
            parents[parent] = get("https://www.gov.uk/api/content" + parent)
            (raw / (slug(parent) + ".api.json")).write_bytes(parents[parent])
            time.sleep(0.5)
        if page is None:  # Resolve the single HTML publication attached to the standard.
            meta = json.loads(parents[parent])
            pages = [a["url"] for a in meta["details"]["attachments"] if a.get("url", "").startswith(parent + "/")
                     and re.search(r"(?i)standard", a.get("title", ""))
                     and not re.search(r"(?i)continuous|assess|pipeline|guidance", a.get("title", ""))]
            if len(pages) != 1:
                raise RuntimeError(f"{key}: expected one HTML standard, found {pages}")
            page = pages[0]
        for suffix, url in ((".api.json", "https://www.gov.uk/api/content" + page), (".page.html", "https://www.gov.uk" + page)):
            body = get(url)
            (raw / (key + suffix)).write_bytes(body)
            receipts.append({"key": key, "url": url, "sha256": sha(body), "bytes": len(body),
                             "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
            time.sleep(0.5)
        receipts.append({"key": key, "html_publication_path": page, "parent_path": parent})
    (raw / "retrieval-receipts.json").write_text(json.dumps(receipts, indent=2) + "\n", encoding="utf-8")


class Blocks(HTMLParser):
    """Flatten GOV.UK govspeak into ordered blocks: (kind, text)."""

    BLOCK = {"p", "li", "h2", "h3", "h4", "h5", "tr", "figcaption", "dt", "dd"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.stack, self.cells, self.buffer, self.images = [], [], [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.images += 1
        if tag in self.BLOCK:
            self.flush()
            self.stack.append(tag)
        if tag in {"td", "th"}:
            self.flush_cell()
        if tag == "br":
            self.buffer.append(" ")

    def handle_endtag(self, tag):
        if tag in {"td", "th"}:
            self.flush_cell()
        if tag in self.BLOCK:
            if tag == "tr":
                self.flush_cell()
                if any(self.cells):
                    self.blocks.append(("row", " | ".join(self.cells)))
                self.cells = []
            else:
                self.flush()
            if self.stack and self.stack[-1] == tag:
                self.stack.pop()

    def handle_data(self, data):
        self.buffer.append(data)

    def text(self):
        value = " ".join("".join(self.buffer).split())
        self.buffer = []
        return value

    def flush_cell(self):
        if self.stack and self.stack[-1] == "tr":
            value = self.text()
            if value:
                self.cells.append(value)

    def flush(self):
        if self.stack and self.stack[-1] == "tr":
            return
        value = self.text()
        if value:
            kind = self.stack[-1] if self.stack else "p"
            self.blocks.append(("heading" if kind.startswith("h") else "item" if kind == "li" else "p", value,
                                int(kind[1]) if kind.startswith("h") else 0))


def blocks(body: str):
    parser = Blocks()
    parser.feed(body)
    parser.flush()
    out = []
    for block in parser.blocks:
        kind, text = block[0], block[1]
        level = block[2] if len(block) > 2 else 0
        out.append((kind, text, level))
    return out, parser.images


_NUMBERED = re.compile(r"^((?:\d+\.)*\d+)\.?\s*(?=[A-Z])(.+)$")


def heading(text: str) -> tuple[str | None, str]:
    match = _NUMBERED.match(text.replace("\xa0", " "))
    return (match[1], match[2].strip()) if match else (None, text.strip())


def sentences(text: str, limit: int) -> list[str]:
    """Split an over-long paragraph at sentence boundaries without altering any word."""
    parts, current = [], ""
    for sentence in re.split(r"(?<=[.;:!?])\s+", text):
        candidate = f"{current} {sentence}".strip()
        if current and len(candidate.encode()) > limit:
            parts.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        parts.append(current)
    if any(len(p.encode()) > limit for p in parts):
        raise ValueError("A single sentence exceeds the chunk limit.")
    return parts


def lines_for(kind: str, text: str) -> list[str]:
    prefix = {"item": "- ", "row": "", "p": ""}.get(kind, "")
    return [prefix + text] if len((prefix + text).encode()) <= CHUNK_BYTES else [prefix + s for s in sentences(text, CHUNK_BYTES - 4)]


def records_for(key: str, title: str, items: list[tuple[str, str, int]]):
    """Group blocks into sections at top-level headings; split sections into catalog-sized records."""
    sections, current = [], None
    top = min((level for kind, _, level in items if kind == "heading"), default=2)
    for kind, text, level in items:
        if kind == "heading" and level == top:
            ref, name = heading(text)
            current = {"ref": ref, "heading": name, "blocks": [("heading", name, level)]}
            sections.append(current)
            continue
        if current is None:
            current = {"ref": "0", "heading": "Opening text (untitled in source)", "blocks": []}
            sections.append(current)
        if kind == "heading":
            ref, name = heading(text)
            current["blocks"].append(("heading", name, level))
            current.setdefault("subsections", []).append({"ref": ref, "heading": name})
        else:
            current["blocks"].append((kind, text, level))
    records, split_paragraphs = [], 0
    for number, section in enumerate(sections, start=1):
        chunks, lines = [], []
        for kind, text, _ in section["blocks"]:
            new = ["# " + text] if kind == "heading" else lines_for(kind, text)
            split_paragraphs += len(new) > 1
            for line in new:
                # A heading always opens a chunk so the assessor can associate the following lines with it.
                if lines and (line.startswith("# ") or len("\n".join(lines + [line]).encode()) > CHUNK_BYTES):
                    chunks.append("\n".join(lines))
                    lines = []
                lines.append(line)
        if lines:
            chunks.append("\n".join(lines))
        parts, part = [], []
        for chunk in chunks:
            if part and (len(part) == RECORD_CHUNKS or len("\n\n".join(part + [chunk]).encode()) > RECORD_BYTES):
                parts.append(part)
                part = []
            part.append(chunk)
        if part:
            parts.append(part)
        for index, part in enumerate(parts, start=1):
            titled = bool(section["blocks"]) and section["blocks"][0][0] == "heading"
            if titled and not part[0].startswith("# "):  # Continuation records repeat the source heading.
                part = [f"# {section['heading']}"] + part
            text = "\n\n".join(part)
            suffix = f"-p{index}" if len(parts) > 1 else ""
            ref = section["ref"] or str(number)
            records.append({
                "record_key": f"{key}-s{number:02d}{suffix}", "section_ref": ref, "section_heading": section["heading"],
                "part": index, "parts": len(parts),
                "title": f"{title} §{ref} {section['heading']}" + (f" (part {index} of {len(parts)})" if len(parts) > 1 else ""),
                "subsections": section.get("subsections", []), "text": text, "sha256": sha(text.encode()),
                "chunks": len(part), "bytes": len(text.encode()),
            })
    return records, split_paragraphs


_VERSION = re.compile(r"\b[Vv]ersion\s+(\d+(?:\.\d+)?)\b")
_LICENCE = re.compile(r"Open Government Licence v3\.0")


def build(raw: Path, output: Path) -> None:
    receipts = json.loads((raw / "retrieval-receipts.json").read_bytes())
    documents = []
    for key, title, access, parent, _ in SOURCES:
        page = json.loads((raw / (key + ".api.json")).read_bytes())
        rendered = (raw / (key + ".page.html")).read_bytes()
        rendered_text = html.unescape(re.sub(r"<[^>]+>", " ", rendered.decode("utf-8")))
        licence = re.search(r"This publication is licensed under the terms of the Open Government Licence v3\.0[^.]*\.", " ".join(rendered_text.split()))
        crown = re.search(r"©\s*Crown copyright\s*\d{4}", " ".join(rendered_text.split()))
        if not licence or not crown:
            raise RuntimeError(f"{key}: licence statement not found on the rendered page.")
        parent_meta = json.loads((raw / (slug(parent) + ".api.json")).read_bytes())
        items, images = blocks(page["details"]["body"])
        records, split = records_for(key, title, items)
        history = [{"date": h["public_timestamp"][:10], "note": " ".join(h["note"].split())}
                   for h in parent_meta["details"].get("change_history", [])]
        stated = sorted({m for h in history for m in _VERSION.findall(h["note"])}, key=lambda v: [int(x) for x in v.split(".")])
        body_versions = sorted({m for _, t, _ in items for m in _VERSION.findall(t)}, key=lambda v: [int(x) for x in v.split(".")])
        receipt = {r["url"]: r for r in receipts if "url" in r and r["key"] == key}
        api_url = "https://www.gov.uk/api/content" + page["base_path"]
        documents.append({
            "key": key, "title": page["title"].strip(), "short_title": title, "publisher": PUBLISHER,
            "organisation": [o["title"] for o in page.get("links", {}).get("organisations", [])]
                            or [o["title"] for o in parent_meta.get("links", {}).get("organisations", [])],
            "source_url": "https://www.gov.uk" + page["base_path"], "content_api_url": api_url,
            "parent_publication_url": "https://www.gov.uk" + parent,
            "licence": LICENCE, "licence_url": LICENCE_URL,
            "licence_evidence": {"crown_copyright": crown[0], "statement": licence[0],
                                 "page_sha256": sha(rendered), "page_url": "https://www.gov.uk" + page["base_path"]},
            "first_published": (page.get("first_published_at") or "")[:10] or None,
            "public_updated": page["public_updated_at"][:10],
            "parent_first_published": (parent_meta["details"].get("first_public_at") or parent_meta.get("first_published_at") or "")[:10] or None,
            "parent_public_updated": parent_meta["public_updated_at"][:10],
            "change_history": history,
            "version_statements": {"change_history_mentions": stated, "body_mentions": body_versions},
            "retrieved_at": receipt[api_url]["retrieved_at"], "api_sha256": receipt[api_url]["sha256"],
            "extraction_method": "GOV.UK Content API details.body (govspeak HTML) -> stdlib html.parser block flattening",
            "simulated_access_class": access, "demonstration_category": CATEGORY[access],
            "limitations": {"images_omitted": images, "paragraphs_split_at_sentence_boundaries": split,
                            "hyperlink_targets_omitted": True, "effective_date_stated_by_source": False},
            "sections": len({r["section_ref"] for r in records}), "records": records,
        })
    corpus = {"corpus": CORPUS_ID, "authentic": True, "synthetic": False,
              "description": "UK Government Functional Standards and grants minimum-requirement guidance, published on GOV.UK.",
              "licence": LICENCE, "licence_url": LICENCE_URL,
              "attribution": "Contains public sector information licensed under the Open Government Licence v3.0.",
              "access_overlay": "SIMULATED demonstration classes over public documents; not the publisher's permission model.",
              "builder": "scripts/build_public_corpus.py", "documents": documents}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(corpus, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"documents": len(documents), "records": sum(len(d["records"]) for d in documents),
                      "chunks": sum(r["chunks"] for d in documents for r in d["records"]),
                      "sha256": sha(output.read_bytes())}))


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    {"fetch": lambda raw: fetch(Path(raw)), "build": lambda raw, out: build(Path(raw), Path(out))}[command](*args)
