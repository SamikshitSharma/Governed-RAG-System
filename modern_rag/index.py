"""Immutable synthetic index and deterministic permission-scoped dense/BM25 fusion."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from authorization import permits, permits_stored
from config import get_allowed_authorities
from experiments.corpus import DATA, corpus_chunks
from models import DocumentChunk
from modern_rag.providers import DIMENSIONS, EMBED, RUNTIME, Unavailable

CORPUS_HASH = "88f57ed07551d75bce0fa46fa2e049471571567fc329a83e1e28b149cffd38da"
PREPROCESSING = "utf8-verbatim-l2-v1"
CANDIDATES = 12
PRIMARY = 6
CONTEXT = 10
INDEX = RUNTIME / "semantic-v1.sqlite"
CACHED = RUNTIME / "embedding-cache-v1.sqlite"
STOP = frozenset("a an the of to in is are was were what which how who and for could would please tell me we our does do".split())
ALIASES = {"sla": "service level agreement", "pto": "paid time off", "ci": "continuous integration pipeline"}


def terms(text: str) -> list[str]:
    return [word for token in re.findall(r"[a-z0-9]+", text.casefold()) if token not in STOP
            for word in ALIASES.get(token, token).split()]


def unit(vector, dimension: int) -> list[float]:
    if len(vector) != dimension or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector):
        raise ValueError("Embedding shape does not match the configured vector space.")
    scale = math.hypot(*vector)
    if scale <= 0 or not math.isfinite(scale):
        raise ValueError("Embedding has no finite nonzero norm.")
    return [v / scale for v in vector]


def snapshot() -> tuple[str, list[DocumentChunk]]:
    raw = (DATA / "corpus-v1.json").read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != CORPUS_HASH:
        raise RuntimeError("Approved synthetic snapshot differs from its frozen digest.")
    corpus = json.loads(raw)
    return corpus["version"], corpus_chunks(corpus)


def metadata(chunk: DocumentChunk) -> tuple[str, str]:
    return chunk.metadata.authority, json.dumps(chunk.metadata.allowed_roles, separators=(",", ":"))


def _cache_key(text: str, model: str, dimension: int) -> str:
    digest = hashlib.sha256(text.encode()).hexdigest()
    return f"{model}:{dimension}:{PREPROCESSING}:{digest}"


def vectors_for(chunks, cache_path, embed, model, dimension):
    with closing(sqlite3.connect(cache_path, timeout=5)) as conn:
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector TEXT NOT NULL)")
        missing = {}
        vectors = {}
        for chunk in chunks:
            key = _cache_key(chunk.text, model, dimension)
            row = conn.execute("SELECT vector FROM vectors WHERE key=?", (key,)).fetchone()
            if row is None:
                missing[key] = chunk.text
            else:
                vectors[key] = unit(json.loads(row[0]), dimension)
        entries = list(missing.items())
        for start in range(0, len(entries), 5):
            batch = entries[start:start + 5]
            result = embed([text for _, text in batch], "index_embedding")
            if len(result) != len(batch):
                raise ValueError("Embedding batch length mismatch.")
            with conn:
                for (key, _), vector in zip(batch, result, strict=True):
                    normalized = unit(vector, dimension)
                    conn.execute("INSERT OR IGNORE INTO vectors VALUES (?,?)", (key, json.dumps(normalized)))
                    row = conn.execute("SELECT vector FROM vectors WHERE key=?", (key,)).fetchone()
                    vectors[key] = unit(json.loads(row[0]), dimension)
        return [vectors[_cache_key(chunk.text, model, dimension)] for chunk in chunks]


class SemanticIndex:
    def __init__(self, file: Path, version: str, chunks: list[DocumentChunk], model=EMBED,
                 dimension=DIMENSIONS, corpus_hash=CORPUS_HASH):
        self.file = file
        self.chunks = {c.chunk_id: c for c in chunks}
        if not self.chunks or len(self.chunks) != len(chunks) or len(chunks) > 512:
            raise ValueError("Synthetic index is limited to 512 unique chunks.")
        self.manifest = dict(schema=1, backend="exact-cosine-sqlite", model=model, dimensions=dimension,
                             normalization="l2-unit", preprocessing=PREPROCESSING, corpus_version=version,
                             corpus_sha256=corpus_hash, chunks=len(chunks),
                             documents=len({chunk.metadata.doc_id for chunk in chunks}))

    def build(self, cache: Path, embed):
        if self.file.exists():
            raise FileExistsError("An immutable semantic index already exists.")
        entries = list(self.chunks.values())
        vectors = vectors_for(entries, cache, embed, self.manifest["model"], self.manifest["dimensions"])
        temp = self.file.with_name(f".{self.file.name}.{uuid4().hex}.tmp")
        try:
            with closing(sqlite3.connect(temp)) as conn, conn:
                conn.execute("CREATE TABLE manifest (configuration TEXT NOT NULL)")
                conn.execute("CREATE TABLE chunks (chunk_id TEXT PRIMARY KEY, authority TEXT NOT NULL,"
                             " acl TEXT NOT NULL, vector TEXT NOT NULL)")
                conn.execute("INSERT INTO manifest VALUES (?)", (json.dumps(self.manifest),))
                conn.executemany("INSERT INTO chunks VALUES (?,?,?,?)",
                                 ((chunk.chunk_id, *metadata(chunk), json.dumps(vector))
                                  for chunk, vector in zip(entries, vectors, strict=True)))
            # Publish with create-if-absent semantics. A failed build never replaces a ready index.
            os.link(temp, self.file)
        finally:
            temp.unlink(missing_ok=True)

    def _connect(self):
        conn = sqlite3.connect(self.file.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            matches = conn.execute("SELECT configuration FROM manifest").fetchall()
            if len(matches) != 1 or json.loads(matches[0][0]) != self.manifest:
                raise Unavailable("Semantic index configuration mismatch.")
            return conn
        except Exception:
            conn.close()
            raise

    def ready(self) -> bool:
        try:
            with closing(self._connect()) as conn:
                return conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == len(self.chunks)
        except (OSError, ValueError, sqlite3.Error, Unavailable):
            return False

    def allowed(self, chunk: DocumentChunk, role: str) -> bool:
        return permits(role, chunk.metadata.authority, chunk.metadata.allowed_roles)

    def rows(self, role: str) -> dict:
        authorities = sorted(get_allowed_authorities(role))
        if not authorities:
            return {}
        placeholders = ",".join("?" for _ in authorities)
        with closing(self._connect()) as conn:
            records = conn.execute(
                f"SELECT chunk_id, authority, acl, vector FROM chunks WHERE authority IN ({placeholders})",
                authorities,
            ).fetchall()
        scoped = {}
        for key, authority, acl, vector in records:
            chunk = self.chunks.get(key)
            meta = dict(doc_id=chunk.metadata.doc_id if chunk else None, chunk_id=key,
                        authority=authority, allowed_roles=acl)
            if chunk and (authority, acl) == metadata(chunk) and permits_stored(role, key, meta):
                scoped[key] = unit(json.loads(vector), self.manifest["dimensions"])
        return scoped

    def retrieve(self, question: str, role: str, embed) -> dict:
        vectors = self.rows(role)
        if not vectors:
            return {"dense": [], "lexical": [], "primary": [], "context": []}
        response = embed([question], "query_embedding")
        if len(response) != 1:
            raise Unavailable("Query embedding count mismatch.")
        query = unit(response[0], self.manifest["dimensions"])
        cosine = {key: math.fsum(a * b for a, b in zip(query, vector, strict=True))
                  for key, vector in vectors.items()}
        dense = sorted(vectors, key=lambda key: (-cosine[key], key))[:CANDIDATES]
        lexical_scores = bm25(question, {key: self.chunks[key].text for key in vectors})
        lexical = sorted(lexical_scores, key=lambda key: (-lexical_scores[key], key))[:CANDIDATES]
        scores = Counter()
        for ranking in (dense, lexical):
            for rank, key in enumerate(ranking, 1):
                scores[key] += 1 / (30 + rank)
        fused = sorted(scores, key=lambda key: (-scores[key], key))
        # Spread first-pass hits across documents before filling remaining positions.
        primary, deferred, seen = [], [], set()
        for key in fused:
            doc_id = self.chunks[key].metadata.doc_id
            (deferred if doc_id in seen else primary).append(key)
            seen.add(doc_id)
        primary = (primary + deferred)[:PRIMARY]
        context = self.expand(primary, set(vectors), role)
        # Keep a lexical route and an independent dense route, then expand related
        # records inside the already authorized full context. Retrieval metrics
        # continue to use the unchanged six primary ranks.
        seeds = [key for key in dict.fromkeys(dense[:2] + lexical[:2]) if key in context]
        assessment_context = self.expand(seeds, set(context), role)
        return {"dense": dense, "lexical": lexical, "primary": primary, "context": context,
                "assessment_context": assessment_context}

    def expand(self, primary: list[str], authorized_ids: set[str], role: str) -> list[str]:
        accepted = [key for key in primary if key in authorized_ids and self.allowed(self.chunks[key], role)]
        keep = dict.fromkeys(accepted)
        for key in accepted:
            chunk = self.chunks[key]
            meta = chunk.metadata
            for peer in sorted(authorized_ids):
                if len(keep) >= CONTEXT:
                    return list(keep)
                other = self.chunks[peer]
                comparable = (meta.extra.get("evidence_series")
                              and meta.extra.get("evidence_series") == other.metadata.extra.get("evidence_series")
                              and meta.extra.get("evidence_scope") == other.metadata.extra.get("evidence_scope"))
                nearby = (meta.doc_id == other.metadata.doc_id and
                          (other.metadata.chunk_index == 0 or abs(meta.chunk_index - other.metadata.chunk_index) <= 1))
                if (comparable or nearby) and self.allowed(other, role):
                    keep[peer] = None
        return list(keep)


def bm25(question: str, documents: dict[str, str]) -> dict[str, float]:
    if not documents:
        return {}
    tokens = {key: Counter(terms(text)) for key, text in documents.items()}
    length = {key: sum(counts.values()) for key, counts in tokens.items()}
    average = max(1, sum(length.values()) / len(tokens))
    scores = Counter()
    for token in sorted(set(terms(question))):
        frequency = sum(token in counts for counts in tokens.values())
        inverse = math.log1p((len(tokens) - frequency + 0.5) / (frequency + 0.5))
        for key, counts in tokens.items():
            count = counts[token]
            if count:
                scores[key] += inverse * (count * 2.2) / (count + 1.2 * (0.25 + 0.75 * length[key] / average))
    return dict(scores)
