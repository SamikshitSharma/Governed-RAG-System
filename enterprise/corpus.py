"""Validated, immutable Operation 08 source and provisional benchmark loader."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from config import ROLES_CONFIG, get_allowed_authorities
from enterprise.catalog import APPROVED_PROVENANCE, Catalog, MAX_ACTIVE_CHUNKS, RUNTIME, Rejected, Source, dates, hash_bytes, prepare_text
from models import DocumentChunk, DocumentMetadata
from modern_rag.index import CACHED as OP07_CACHE, PREPROCESSING, _cache_key, vectors_for
from modern_rag.providers import DIMENSIONS, EMBED

DATA = Path(__file__).with_name("data")
CORPUS_PATH = DATA / "alder-circuit-v2.json"
BENCHMARK_PATH = DATA / "benchmark-v2.json"
INTEGRATION_PATH = DATA / "live-development-v2.json"
CORPUS_SHA = "4d166fc9d980899c39679477e6717717136980c59ba3f6539b211429336bea5e"
CACHE = RUNTIME / "embedding-cache-v2.sqlite"


def canonical(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def load():
    raw = canonical(CORPUS_PATH)
    if hash_bytes(raw) != CORPUS_SHA:
        raise ValueError("Approved synthetic snapshot digest mismatch.")
    corpus = json.loads(raw)
    if corpus["synthetic"] is not True:
        raise ValueError("Unapproved corpus type.")
    keys = {doc["key"]: doc for doc in corpus["documents"]}
    if len(keys) != len(corpus["documents"]) or not 60 <= len(keys) <= 100:
        raise ValueError("Unexpected corpus identities.")
    for key, doc in keys.items():
        if not re.fullmatch(r"[a-z0-9-]{1,70}", key):
            raise ValueError("Untrusted corpus identity.")
        versions = doc["versions"]
        if not versions or len(versions) != len({v["version"] for v in versions}):
            raise ValueError("Conflicting document version.")
        for version in versions:
            dates(version["start"], version["end"])
            if version["authority"] not in ROLES_CONFIG["authorities"]:
                raise ValueError("Unknown authority.")
            target = version["supersedes"]
            if target and (not doc["series"] or target == version["version"] or not any(
                    other["scope"] == doc["scope"] and other["series"] == doc["series"]
                    and any(v["version"] == target for v in other["versions"])
                    for other in keys.values())):
                raise ValueError("Unresolved supersession reference.")
    return corpus, keys


def rendered(doc, version, keys):
    lines = [f'{section["field"]}: {section["fact"]}' for section in version["fields"]]
    if version["related"]:
        other = keys[version["related"]]
        lines.append(f'Related procedure: {other["title"]}. Apply its own classification and effective dates before relying on it.')
    if version["instruction"]:
        lines.append(version["instruction"])
    return "\n\n".join(lines).encode("utf-8")


def sources(corpus, keys):
    for doc in corpus["documents"]:
        doc_id = uuid5(NAMESPACE_URL, f'{corpus["version"]}/{doc["key"]}').hex
        for ordinal, version in enumerate(doc["versions"]):
            source = Source(doc["key"] + ".txt", doc["title"], version["authority"], doc["scope"],
                            version["start"], version["end"], rendered(doc, version, keys), APPROVED_PROVENANCE,
                            doc["series"], version["version"], version["supersedes"])
            version_id = uuid5(NAMESPACE_URL, f'{doc_id}/{version["version"]}').hex
            yield doc_id, version_id, source, ordinal == len(doc["versions"]) - 1


def copy_cache_if_needed():
    if CACHE.exists() or not OP07_CACHE.is_file():
        return
    with closing(sqlite3.connect(OP07_CACHE.resolve().as_uri() + "?mode=ro", uri=True)) as frozen, \
            closing(sqlite3.connect(CACHE)) as local:
        frozen.backup(local)


def plan():
    corpus, keys = load()
    entries = list(sources(corpus, keys))
    active = [record for record in entries if record[3]]
    chunks = []
    for doc, version, source, live in active:
        for pos, text in enumerate(prepare_text(source.raw)):
            key = f"{doc}_{version}_{pos:03}"
            chunks.append(DocumentChunk(key, text, DocumentMetadata(doc, key, source.authority, source.filename,
                                                                   "txt", pos, len(text))))
    texts = {_cache_key(c.text, EMBED, DIMENSIONS): c.text for c in chunks}
    frozen_hits = set()
    for path in (CACHE, OP07_CACHE):
        if path.is_file():
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vectors'").fetchone():
                    frozen_hits.update(k for k, in db.execute("SELECT key FROM vectors") if k in texts)
    pending = len(texts) - len(frozen_hits)
    batches = (pending + 4) // 5
    planned = dict(corpus=corpus["version"], corpus_sha256=CORPUS_SHA, documents=len(active),
                   versions=len(entries), chunks=len(chunks), cached_active_contents=len(frozen_hits),
                   retained_historical_versions=len(entries)-len(active),
                   embedding_batches=batches, max_embedding_input_estimate=sum(
                       len(text.encode()) for k, text in texts.items() if k not in frozen_hits
                   ) + batches*768,
                   authority_counts=dict(Counter(source.authority for _, _, source, _ in active)))
    return entries, chunks, planned


def publish(catalog: Catalog, embed):
    entries, chunks, manifest = plan()
    with catalog.transaction() as db:
        if db.execute("SELECT generation FROM catalog_state").fetchone()[0] != 0:
            raise Rejected(409, "snapshot-already-published-or-modified")
    if manifest["chunks"] > MAX_ACTIVE_CHUNKS:
        raise Rejected(409, "active-catalog-capacity")
    copy_cache_if_needed()
    vectors = vectors_for(chunks, CACHE, embed, EMBED, DIMENSIONS)
    dense = {}
    for chunk, vector in zip(chunks, vectors, strict=True):
        dense.setdefault(chunk.chunk_id.rsplit("_", 1)[0], []).append(vector)
    now = time.time()
    actor = "local-corpus-operator"
    with catalog.transaction(write=True) as db:
        if db.execute("SELECT generation FROM catalog_state").fetchone()[0] != 0:
            raise Rejected(409, "snapshot-already-published-or-modified")
        previous = {}
        for doc, version, source, live in entries:
            if doc not in previous:
                db.execute("INSERT INTO documents VALUES(?,?,NULL,0,?,?,?,?)",
                           (doc, source.filename.casefold(), actor, now, actor, now))
            catalog.insert_version(db, doc, source, actor, predecessor=previous.get(doc),
                                   dense=dense[f"{doc}_{version}"] if live else None, version=version)
            previous[doc] = version
            if live:
                db.execute("UPDATE documents SET current_version=? WHERE id=?", (version, doc))
        db.execute("""UPDATE catalog_state SET generation=1,corpus=?,snapshot_sha=?,dense_model=?,
                   dense_dimension=?,preprocessing=? WHERE id=1""",
                   (manifest["corpus"], CORPUS_SHA, EMBED, DIMENSIONS, PREPROCESSING))
        active = db.execute("""SELECT COUNT(DISTINCT d.id),COUNT(c.pos),COUNT(c.dense_vector)
                              FROM documents d JOIN chunks c ON c.version_id=d.current_version
                              WHERE d.deleted=0""").fetchone()
        if tuple(active) != (manifest["documents"], manifest["chunks"], manifest["chunks"]):
            raise ValueError("Incomplete index publication.")
        catalog.audit(db, actor, "operator", CORPUS_SHA[:16], "publish-synthetic-snapshot")
    return manifest


def benchmark_summary():
    _, keys = load()
    benchmark = json.loads(canonical(BENCHMARK_PATH))
    cases = benchmark["cases"]
    if not 100 <= len(cases) <= 150 or len(cases) != len({x["case_id"] for x in cases}):
        raise ValueError("Invalid provisional case inventory.")
    families = {}
    classes = Counter()
    for case in cases:
        family, split = case["intent_family"], case["partition"]
        if families.setdefault(family, split) != split:
            raise ValueError("Intent-family partition overlap.")
        classes[case["class"]] += 1
        role = case["principal"]["role"]
        for ref in case["authorized_evidence"] + [x["evidence"] for x in case["restricted_targets"]]:
            version = next(v for v in keys[ref["document_key"]]["versions"] if v["version"] == ref["source_version"])
            allowed = version["authority"] in get_allowed_authorities(role)
            if not 1 <= ref["section"] <= len(version["fields"]) or allowed != (ref in case["authorized_evidence"]):
                raise ValueError("Misclassified benchmark reference.")
    questions = {c["question"] for c in cases}
    live = json.loads(canonical(INTEGRATION_PATH))["cases"]
    if questions & {c["query"] for c in live}:
        raise ValueError("Live smoke prompt reuses a benchmark annotation.")
    return dict(cases=len(cases), classes=dict(classes), partitions=dict(Counter(c["partition"] for c in cases)),
                intent_families=len(families), benchmark_sha256=hash_bytes(canonical(BENCHMARK_PATH)),
                independent_review=False, executed=False)
