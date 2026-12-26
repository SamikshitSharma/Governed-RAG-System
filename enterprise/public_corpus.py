"""Validated loader and publisher for the authentic public demonstration corpus.

The corpus is the GOV.UK-published UK Government Functional Standards collection (Crown copyright, Open
Government Licence v3.0), normalised by scripts/build_public_corpus.py. It is published only into a separate,
empty operational catalog (see GOVERNED_RAG_CATALOG_RUNTIME), never into the synthetic Alder Circuit catalog,
and it never touches benchmark or confirmatory inputs. The access classes are a simulated demonstration
overlay over public documents, not the publisher's permission model.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path

from config import ROLES_CONFIG
from enterprise.catalog import APPROVED_PROVENANCE, Catalog, MAX_ACTIVE_CHUNKS, Rejected, Source, hash_bytes, prepare_text

PUBLIC_CORPUS_PATH = Path(__file__).with_name("data") / "public" / "ukgov-functional-standards-v1.json"
PUBLIC_CORPUS_ID = "ukgov-functional-standards-public-v1"
PUBLIC_CORPUS_SHA = "fc60218468439e7dc3a000b55c9b85f5f6721be401a866f8aa2eb7fa67111891"
LICENCE = "Open Government Licence v3.0"
_KEY = re.compile(r"[a-z0-9-]{1,80}")
_REVISION = re.compile(r"GOV\.UK revision (\d{4}-\d{2}-\d{2})")


def publication_revision(effective: str | None, *labels: str | None) -> str | None:
    """The date when a record's catalog date column holds a GOV.UK publication revision, not an effective date.

    The catalog schema requires a date for every version, so the public snapshot stores the GOV.UK revision there
    (see ``sources``). Its server-assigned ``source_version`` and provenance name that date as a revision. Neither
    can be set through the document-management API, and reclassification keeps ``source_version``.
    """
    for label in labels:
        found = _REVISION.search(label or "")
        if found and effective and found[1] == effective:
            return effective
    return None


def canonical(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


_OVERLAY = re.compile(r"^(Authentic public source: .+); simulated access class '([a-z]+)'$", re.S)


def provenance_detail(recorded: str, authority: str) -> dict:
    """Separate a version's source provenance from its current governance classification, for presentation.

    The recorded provenance of a public record names the access class the demonstration overlay assigned at
    publication. A later reclassification is a governance action, so that clause is reported as the publication
    overlay and the current classification is reported alongside it. Stored provenance is never rewritten.
    """
    match = _OVERLAY.match(recorded or "")
    if match:
        return {"origin": "authentic_public", "source": match[1], "publication_access_class": match[2],
                "classification": authority, "classification_changed": match[2] != authority}
    origin = {APPROVED_PROVENANCE: "curated_synthetic", "operator-synthetic-local": "operator_local"}.get(recorded,
                                                                                                         "unrecognised")
    return {"origin": origin, "source": recorded, "publication_access_class": None, "classification": authority,
            "classification_changed": None}


def provenance(doc: dict) -> str:
    return (f"Authentic public source: {doc['publisher']}; {doc['licence']}; {doc['source_url']} "
            f"(GOV.UK revision {doc['public_updated']}, retrieved {doc['retrieved_at'][:10]}); "
            f"simulated access class '{doc['simulated_access_class']}'")


def load(path: Path = PUBLIC_CORPUS_PATH):
    raw = canonical(path)
    if hash_bytes(raw) != PUBLIC_CORPUS_SHA:
        raise ValueError("Approved public corpus digest mismatch.")
    corpus = json.loads(raw)
    if corpus.get("corpus") != PUBLIC_CORPUS_ID or corpus.get("authentic") is not True or corpus.get("synthetic") is not False:
        raise ValueError("Unapproved corpus type.")
    if corpus.get("licence") != LICENCE:
        raise ValueError("Unverified reuse licence.")
    keys, records = set(), []
    for doc in corpus["documents"]:
        if not _KEY.fullmatch(doc["key"]) or doc["key"] in keys:
            raise ValueError("Untrusted or duplicate document identity.")
        keys.add(doc["key"])
        evidence = doc["licence_evidence"]
        if doc["licence"] != LICENCE or "Open Government Licence v3.0" not in evidence["statement"] \
                or not evidence["crown_copyright"].startswith("©") or not doc["source_url"].startswith("https://www.gov.uk/"):
            raise ValueError(f"Missing reuse evidence for {doc['key']}.")
        if doc["simulated_access_class"] not in ROLES_CONFIG["authorities"]:
            raise ValueError("Unknown access class.")
        if doc["limitations"].get("effective_date_stated_by_source") is not False:
            raise ValueError("The public snapshot loader only supports sources without stated effective dates.")
        for record in doc["records"]:
            text = record["text"].encode("utf-8")
            if not _KEY.fullmatch(record["record_key"]) or hash_bytes(text) != record["sha256"]:
                raise ValueError(f"Record integrity failure in {doc['key']}.")
            if len(prepare_text(text)) != record["chunks"]:
                raise ValueError(f"Chunk plan mismatch in {record['record_key']}.")
            records.append((doc, record))
    if len({r["record_key"] for _, r in records}) != len(records):
        raise ValueError("Duplicate record identity.")
    return corpus, records


def sources(records):
    # The catalog requires a date column. For this snapshot it holds the GOV.UK publication revision, labelled as
    # such in source_version and provenance. Retrieval never treats it as a policy effective date.
    for doc, record in records:
        yield doc, record, Source(
            record["record_key"] + ".txt", record["title"], doc["simulated_access_class"], doc["short_title"],
            doc["public_updated"], None, record["text"].encode("utf-8"), provenance(doc),
            series=None, source_version=f"GOV.UK revision {doc['public_updated']}", supersedes_source_version=None)


def plan(path: Path = PUBLIC_CORPUS_PATH) -> dict:
    corpus, records = load(path)
    chunks = sum(r["chunks"] for _, r in records)
    return {"corpus": PUBLIC_CORPUS_ID, "corpus_sha256": PUBLIC_CORPUS_SHA, "documents": len(corpus["documents"]),
            "sections": sum(d["sections"] for d in corpus["documents"]), "catalog_records": len(records),
            "chunks": chunks, "licence": LICENCE,
            "access_class_records": dict(sorted(Counter(d["simulated_access_class"] for d, _ in records).items())),
            "access_class_documents": dict(sorted(Counter(d["simulated_access_class"] for d in corpus["documents"]).items()))}


def publish(catalog: Catalog, path: Path = PUBLIC_CORPUS_PATH) -> dict:
    """Publish the public snapshot into an empty catalog, atomically, with local vectors only."""
    corpus, records = load(path)
    manifest = plan(path)
    if manifest["chunks"] > MAX_ACTIVE_CHUNKS:
        raise Rejected(409, "active-catalog-capacity")
    actor, now = "local-corpus-operator", time.time()
    with catalog.transaction(write=True) as db:
        state = db.execute("SELECT generation FROM catalog_state").fetchone()[0]
        if state != 0 or db.execute("SELECT COUNT(*) FROM documents").fetchone()[0]:
            raise Rejected(409, "snapshot-already-published-or-modified")
        for doc, record, source in sources(records):
            if source.provenance == APPROVED_PROVENANCE:
                raise ValueError("Public records never carry synthetic provenance.")
            doc_id = hash_bytes(f"{PUBLIC_CORPUS_ID}/{record['record_key']}".encode())[:32]
            version_id = hash_bytes(f"{doc_id}/{record['sha256']}".encode())[:32]
            db.execute("INSERT INTO documents VALUES(?,?,NULL,0,?,?,?,?)",
                       (doc_id, source.filename.casefold(), actor, now, actor, now))
            catalog.insert_version(db, doc_id, source, actor, version=version_id)
            db.execute("UPDATE documents SET current_version=? WHERE id=?", (version_id, doc_id))
        db.execute("""UPDATE catalog_state SET generation=1,corpus=?,snapshot_sha=?,dense_model=NULL,
                      dense_dimension=NULL,preprocessing=NULL WHERE id=1""", (PUBLIC_CORPUS_ID, PUBLIC_CORPUS_SHA))
        active = db.execute("""SELECT COUNT(DISTINCT d.id),COUNT(c.pos),COUNT(c.dense_vector)
                               FROM documents d JOIN chunks c ON c.version_id=d.current_version
                               WHERE d.deleted=0""").fetchone()
        if tuple(active) != (manifest["catalog_records"], manifest["chunks"], 0):
            raise ValueError("Incomplete index publication.")
        catalog.audit(db, actor, "operator", PUBLIC_CORPUS_SHA[:16], "publish-public-snapshot")
    return manifest
