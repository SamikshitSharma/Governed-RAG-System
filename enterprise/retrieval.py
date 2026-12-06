"""Read consistent, authorized views of both representations from the same catalog."""
from __future__ import annotations

import json
import math
from time import perf_counter

from authorization import permits
from embeddings import EmbeddingGenerator
from models import DocumentChunk, DocumentMetadata, RetrievedDocument, RetrievalResult
from modern_rag.index import PREPROCESSING, SemanticIndex, bm25, unit
from modern_rag.providers import DIMENSIONS, EMBED
from enterprise.catalog import APPROVED_PROVENANCE, LOCAL_MODEL, Rejected, hash_bytes, prepare_text


class ActiveIndex(SemanticIndex):
    """Use the established hybrid ranker without opening a second index store."""

    def __init__(self, catalog, actor):
        self.actor = actor
        self.chunks = {}
        self.learned = {}
        self.local = {}
        with catalog.transaction() as db:
            if catalog.identity(db, actor.session_digest) != actor:
                raise Rejected(401, "session-inactive")
            state = db.execute("SELECT * FROM catalog_state WHERE id=1").fetchone()
            self.generation = state["generation"]
            self.manifest = dict(model=EMBED, dimensions=DIMENSIONS, corpus=state["corpus"],
                                 snapshot_sha=state["snapshot_sha"], local_model=state["local_model"])
            if state["local_model"] != LOCAL_MODEL:
                raise Rejected(503, "local-index-configuration-mismatch")
            dense_ready = (state["dense_model"], state["dense_dimension"], state["preprocessing"]) == (EMBED, DIMENSIONS, PREPROCESSING)
            for row in db.execute("""SELECT v.* FROM documents d JOIN versions v ON v.id=d.current_version
                                     WHERE d.deleted=0 ORDER BY d.id"""):
                roles = json.loads(row["acl"])
                if not permits(actor.role, row["authority"], roles):
                    continue
                raw = row["content"]
                if hash_bytes(raw) != row["checksum"]:
                    raise Rejected(503, "document-integrity-failed")
                expected = prepare_text(raw)
                rows = db.execute("SELECT * FROM chunks WHERE version_id=? ORDER BY pos", (row["id"],)).fetchall()
                if len(rows) != len(expected) or len(rows) != row["chunk_count"]:
                    raise Rejected(503, "chunk-count-mismatch")
                for pos, (text, chunk) in enumerate(zip(expected, rows, strict=True)):
                    if chunk["pos"] != pos or text != chunk["body"] or hash_bytes(text.encode()) != chunk["checksum"]:
                        raise Rejected(503, "chunk-integrity-failed")
                    key = f'{row["doc_id"]}_{row["id"]}_{pos:03}'
                    meta = DocumentMetadata(
                        row["doc_id"], key, row["authority"], row["filename"], "txt", pos, len(text),
                        version=row["id"], title=row["title"], classification=row["authority"],
                        allowed_roles=roles, extra={
                            "provenance": row["provenance"], "effective_from": row["effective"],
                            "effective_until": row["expires"], "evidence_scope": row["scope"],
                            "evidence_series": row["series"], "governance_version": row["source_version"] or row["id"],
                            "supersedes_version": row["supersedes_source_version"],
                        },
                    )
                    self.chunks[key] = DocumentChunk(key, text, meta)
                    local = json.loads(chunk["local_vector"])
                    if len(local) != 256 or any(type(v) not in (int, float) or not math.isfinite(v) for v in local):
                        raise Rejected(503, "local-index-shape-mismatch")
                    self.local[key] = local
                    if chunk["dense_vector"] is not None:
                        if not dense_ready or row["provenance"] != APPROVED_PROVENANCE:
                            raise Rejected(503, "invalid-hosted-provenance")
                        self.learned[key] = unit(json.loads(chunk["dense_vector"]), DIMENSIONS)

    def rows(self, role):
        if role != self.actor.role:
            return {}
        return {key: vector for key, vector in self.learned.items() if self.allowed(self.chunks[key], role)}


class LocalView:
    def __init__(self, view):
        self.view = view

    def retrieve(self, query, role, top_k):
        started = perf_counter()
        view = self.view
        vector = EmbeddingGenerator(local_dimension=256)._generate_local_embedding(query)
        permitted = {key: view.chunks[key].text for key in view.local
                     if role == view.actor.role and view.allowed(view.chunks[key], role)}
        lexical = bm25(query, permitted)
        scores = {key: max(0, sum(a*b for a,b in zip(vector, view.local[key], strict=True))) for key in permitted}
        order = sorted(scores, key=lambda key: (-bool(lexical.get(key)), -(scores[key] + lexical.get(key, 0)), key))
        order = [key for key in order if scores[key] > 0 or key in lexical][:top_k]
        docs = [RetrievedDocument(key, permitted[key], min(1, scores[key]), view.chunks[key].metadata)
                for key in order]
        mean = sum(d.similarity_score for d in docs)/len(docs) if docs else 0
        return RetrievalResult(query, role, docs, len(permitted), len(permitted), len(docs), mean,
                               docs[0].similarity_score if docs else 0, 0, mean, (perf_counter()-started)*1000)

    def evidence_context(self, documents, role):
        view = self.view
        keys = view.expand([d.chunk_id for d in documents], set(view.local), role)
        return [RetrievedDocument(key, view.chunks[key].text, 0, view.chunks[key].metadata) for key in keys]
