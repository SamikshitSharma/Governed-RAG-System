from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

from authorization import display_name, permits_stored
from config import (
    BASE_DIR,
    COLLECTION_NAME,
    CONFIDENCE_WEIGHTS,
    TOP_K_RETRIEVAL,
    VECTOR_DB_DIR,
    ensure_directories,
    get_allowed_authorities,
)
from embeddings import EmbeddingGenerator
from models import DocumentChunk, DocumentMetadata, RetrievedDocument, RetrievalResult


class VectorStore:
    def __init__(
        self,
        persist_directory: Path | str = VECTOR_DB_DIR,
        embedder: EmbeddingGenerator | None = None,
    ):
        ensure_directories()
        self.persist_directory = Path(persist_directory)
        self.persist_directory.mkdir(parents=True, exist_ok=True)
        self.chroma_directory = self.persist_directory / "chroma"
        self.embedder = embedder or EmbeddingGenerator()
        self.collection_name = f"{COLLECTION_NAME}_{self.embedder.backend}"
        try:
            import chromadb
            from chromadb.config import Settings
        except Exception as exc:
            raise RuntimeError("ChromaDB is required for persistent vector storage.") from exc

        try:
            self.chroma_directory.mkdir(parents=True, exist_ok=True)
            self.backend = "chromadb"
            self.client = chromadb.PersistentClient(
                path=str(self.chroma_directory),
                settings=Settings(anonymized_telemetry=False),
            )
            self.collection = self.client.get_or_create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"},
            )
            self._migrate_legacy_json_if_needed()
        except Exception as exc:
            raise RuntimeError(
                f"Unable to initialize persistent Chroma collection at {self.chroma_directory}."
            ) from exc

    def add_documents(self, chunks: List[DocumentChunk], embeddings: List[List[float]]) -> None:
        if not chunks:
            return

        ids = [chunk.chunk_id for chunk in chunks]
        documents = [chunk.text for chunk in chunks]
        metadatas = [self._serialize_metadata(chunk.metadata) for chunk in chunks]

        for chunk, embedding in zip(chunks, embeddings):
            chunk.embedding = embedding

        self.collection.upsert(
            ids=ids,
            embeddings=embeddings,
            documents=documents,
            metadatas=metadatas,
        )

    def retrieve(self, query: str, user_role: str, top_k: int = TOP_K_RETRIEVAL) -> RetrievalResult:
        start_time = time.time()
        query_embedding = self.embedder.generate_embedding(query)
        allowed_authorities = set(get_allowed_authorities(user_role))
        authority_filter = {"authority": {"$in": sorted(allowed_authorities)}}
        candidate_rows = []
        seen_ids = set()

        raw = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=max(top_k * 5, top_k),
            where=authority_filter,
            include=["documents", "metadatas", "distances"],
        )
        self._append_candidate_rows(candidate_rows, seen_ids, query, user_role, raw)

        # Query each allowed authority as well so a large authorized corpus cannot
        # crowd out a smaller but more relevant authorized corpus.
        for authority in sorted(allowed_authorities):
            raw = self.collection.query(
                query_embeddings=[query_embedding],
                n_results=max(top_k * 3, top_k),
                where={"authority": authority},
                include=["documents", "metadatas", "distances"],
            )
            self._append_candidate_rows(candidate_rows, seen_ids, query, user_role, raw)
        candidate_rows.sort(key=lambda row: row["similarity"], reverse=True)
        candidate_rows = candidate_rows[: max(top_k * 5, top_k)]

        filtered_count = len(candidate_rows)
        top_rows = candidate_rows[:top_k]

        documents: List[RetrievedDocument] = []
        for rank, row in enumerate(top_rows, start=1):
            documents.append(
                RetrievedDocument(
                    chunk_id=row["metadata"].chunk_id,
                    text=row["text"],
                    similarity_score=row["similarity"],
                    metadata=row["metadata"],
                    rank=rank,
                    is_authorized=True,
                )
            )

        avg_similarity = (
            sum(doc.similarity_score for doc in documents) / len(documents)
            if documents
            else 0.0
        )
        top1_similarity = documents[0].similarity_score if documents else 0.0
        coverage_score = self._calculate_coverage_score(
            query,
            [self._document_scoring_text(doc.text, doc.metadata) for doc in documents],
        )
        confidence_score = min(
            1.0,
            (
                CONFIDENCE_WEIGHTS["avg_similarity"] * avg_similarity
                + CONFIDENCE_WEIGHTS["top1_similarity"] * top1_similarity
                + CONFIDENCE_WEIGHTS["coverage_score"] * coverage_score
            ),
        )

        return RetrievalResult(
            query=query,
            user_role=user_role,
            documents=documents,
            total_candidates=filtered_count,
            filtered_count=filtered_count,
            retrieved_count=len(documents),
            avg_similarity=avg_similarity,
            top1_similarity=top1_similarity,
            coverage_score=coverage_score,
            confidence_score=confidence_score,
            retrieval_time_ms=(time.time() - start_time) * 1000,
        )

    def get_collection_stats(self) -> Dict[str, Any]:
        return {
            "backend": self.backend,
            "collection_name": self.collection_name,
            "total_chunks": self.collection.count(),
        }

    def get_authority_counts(self) -> Dict[str, int]:
        result = self.collection.get(include=["metadatas"])
        counts: Counter[str] = Counter()
        for metadata in result.get("metadatas", []):
            if not metadata:
                continue
            counts[str(metadata.get("authority") or "public")] += 1
        return dict(counts)

    def evidence_context(self, documents: list[RetrievedDocument], role: str) -> list[RetrievedDocument]:
        """Fetch only the header and adjacent chunks of authorized retrieval hits."""
        positions: dict[str, set[int]] = {}
        for document in documents:
            index = document.metadata.chunk_index
            positions.setdefault(document.metadata.doc_id, set()).update((0, max(0, index - 1), index + 1))

        context = {document.chunk_id: document for document in documents}
        for doc_id, indices in positions.items():
            result = self.collection.get(
                where={"$and": [
                    {"doc_id": doc_id},
                    {"chunk_index": {"$in": sorted(indices)}},
                    {"authority": {"$in": sorted(get_allowed_authorities(role))}},
                ]},
                include=["documents", "metadatas"],
            )
            for chunk_id, text, metadata in zip(result["ids"], result["documents"], result["metadatas"]):
                if chunk_id in context or not permits_stored(role, chunk_id, metadata):
                    continue
                if metadata["doc_id"] != doc_id or metadata.get("chunk_index") not in indices:
                    continue
                try:
                    parsed = self._deserialize_metadata(metadata)
                except (ValueError, TypeError, OverflowError):
                    continue
                context[chunk_id] = RetrievedDocument(chunk_id, text, 0.0, parsed)
        return list(context.values())

    def authorized_inventory(self, role: str) -> tuple[list[str], int]:
        result = self.collection.get(
            where={"authority": {"$in": sorted(get_allowed_authorities(role))}},
            include=["metadatas"],
        )
        names = set()
        count = 0
        for chunk_id, metadata in zip(result["ids"], result["metadatas"] or []):
            if permits_stored(role, chunk_id, metadata):
                count += 1
                name = metadata.get("source_file")
                if isinstance(name, str) and name:
                    names.add(display_name(name))
        return sorted(names), count

    def _append_candidate_rows(
        self,
        candidate_rows: List[Dict[str, Any]],
        seen_ids: set[str],
        query: str,
        role: str,
        raw: Dict[str, Any],
    ) -> None:
        for document, metadata, distance, chunk_id in zip(
            raw.get("documents", [[]])[0],
            raw.get("metadatas", [[]])[0],
            raw.get("distances", [[]])[0],
            raw.get("ids", [[]])[0],
        ):
            if chunk_id in seen_ids or not permits_stored(role, chunk_id, metadata):
                continue
            try:
                meta = self._deserialize_metadata(metadata)
            except (ValueError, TypeError, OverflowError):
                continue
            seen_ids.add(chunk_id)
            base_similarity = max(0.0, 1.0 - float(distance))
            candidate_rows.append(
                {
                    "text": document,
                    "metadata": meta,
                    "similarity": self._score_similarity(
                        query,
                        document,
                        base_similarity,
                        meta,
                    ),
                }
            )

    def clear_collection(self) -> None:
        self.client.delete_collection(name=self.collection_name)
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    def delete_document(self, doc_id: str) -> None:
        self.collection.delete(where={"doc_id": doc_id})

    def storage_target(self) -> Path:
        return self.chroma_directory

    def _migrate_legacy_json_if_needed(self) -> None:
        marker_file = self.persist_directory / f"{self.collection_name}.json.migrated"
        legacy_file = self._find_legacy_json_file()
        if legacy_file is None:
            return

        try:
            records = json.loads(legacy_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Legacy vector file is not valid JSON: {legacy_file}") from exc

        valid_records = [
            record
            for record in records
            if record.get("chunk_id")
            and record.get("text")
            and record.get("embedding")
            and record.get("metadata")
        ]
        current_count = self.collection.count()
        if current_count >= len(valid_records):
            if not marker_file.exists():
                marker_file.write_text(
                    json.dumps(
                        {
                            "legacy_file": str(legacy_file),
                            "migrated_records": len(valid_records),
                            "collection_name": self.collection_name,
                            "existing_records": current_count,
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            return

        for index in range(0, len(valid_records), 500):
            batch = valid_records[index : index + 500]
            self.collection.upsert(
                ids=[str(record["chunk_id"]) for record in batch],
                embeddings=[record["embedding"] for record in batch],
                documents=[str(record["text"]) for record in batch],
                metadatas=[
                    self._serialize_metadata(DocumentMetadata.from_storage_dict(record["metadata"]))
                    for record in batch
                ],
            )
        marker_file.write_text(
            json.dumps(
                {
                    "legacy_file": str(legacy_file),
                    "migrated_records": len(valid_records),
                    "collection_name": self.collection_name,
                    "existing_records": current_count,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    def _find_legacy_json_file(self) -> Path | None:
        candidates = [
            self.persist_directory / f"{self.collection_name}.json",
            BASE_DIR / "vector_db" / f"{self.collection_name}.json",
        ]
        fallback_name = f"{COLLECTION_NAME}_local.json"
        if self.collection_name != f"{COLLECTION_NAME}_local":
            candidates.extend(
                [
                    self.persist_directory / fallback_name,
                    BASE_DIR / "vector_db" / fallback_name,
                ]
            )
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return None

    def _serialize_metadata(self, metadata: DocumentMetadata) -> Dict[str, Any]:
        serialized = {}
        for key, value in metadata.storage_dict().items():
            if isinstance(value, list):
                serialized[key] = json.dumps(value)
            elif value is None:
                serialized[key] = ""
            else:
                serialized[key] = value
        return serialized

    def _deserialize_metadata(self, metadata: Dict[str, Any]) -> DocumentMetadata:
        payload: Dict[str, Any] = {}
        for key, value in metadata.items():
            if key in {"allowed_roles", "tags"} and isinstance(value, str):
                try:
                    payload[key] = json.loads(value)
                except json.JSONDecodeError:
                    payload[key] = [item for item in value.split(",") if item]
            else:
                payload[key] = value
        return DocumentMetadata.from_storage_dict(payload)

    def _calculate_coverage_score(self, query: str, documents: List[str]) -> float:
        query_terms = set(self._query_terms(query))
        if not query_terms or not documents:
            return 0.0

        covered = set()
        for document in documents:
            document_terms = set(self._query_terms(document))
            for token in query_terms:
                if token in document_terms:
                    covered.add(token)
        return len(covered) / len(query_terms)

    def _score_similarity(
        self,
        query: str,
        document: str,
        base_similarity: float,
        metadata: DocumentMetadata,
    ) -> float:
        lexical_similarity = self._lexical_similarity(query, document)
        metadata_bonus = self._metadata_bonus(query, metadata)
        authority_bonus = self._authority_domain_bonus(query, metadata)
        clause_bonus = self._clause_bonus(query, metadata)
        return min(
            1.0,
            max(
                0.0,
                (0.20 * max(0.0, base_similarity))
                + (0.75 * lexical_similarity)
                + metadata_bonus
                + authority_bonus
                + clause_bonus,
            ),
        )

    def _lexical_similarity(self, query: str, document: str) -> float:
        query_terms = self._query_terms(query)
        if not query_terms:
            return 0.0

        document_terms = set(self._query_terms(document))
        overlap = sum(1 for token in query_terms if token in document_terms)
        score = overlap / len(query_terms)

        phrase_bonus = 0.0
        document_phrase_text = " ".join(self._query_terms(document))
        for first, second in zip(query_terms, query_terms[1:]):
            if f"{first} {second}" in document_phrase_text:
                phrase_bonus += 0.1
        return min(1.0, score + min(0.3, phrase_bonus))

    def _query_terms(self, query: str) -> List[str]:
        stopwords = {
            "what",
            "which",
            "when",
            "where",
            "who",
            "why",
            "how",
            "the",
            "and",
            "for",
            "our",
            "your",
            "are",
            "is",
            "does",
            "about",
            "document",
            "documents",
            "mention",
            "mentions",
            "mentioned",
        }
        tokens = re.findall(r"[a-z0-9]+", query.lower())
        return [
            self._normalize_query_token(token)
            for token in tokens
            if len(token) > 1 and token not in stopwords
        ]

    def _normalize_query_token(self, token: str) -> str:
        if len(token) > 5 and token.endswith("ies"):
            return f"{token[:-3]}y"
        if len(token) > 4 and token.endswith("es") and not token.endswith("ses"):
            return token[:-2]
        if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
            return token[:-1]
        return token

    def _clause_bonus(self, query: str, metadata: DocumentMetadata) -> float:
        clause_type = str(metadata.extra.get("clause_type", "") or "").lower()
        if not clause_type:
            return 0.0

        lowered_query = query.lower()
        if clause_type in lowered_query:
            return 0.12

        query_terms = set(self._query_terms(query))
        mapped_terms = {
            "confidentiality": {"confidentiality", "confidential", "non-disclosure", "nda"},
            "termination": {"termination", "term", "survival"},
            "liability": {"liability", "damages", "indemnity", "exclusion"},
            "obligations": {"obligation", "obligations", "duty", "duties"},
            "exceptions": {"exception", "exceptions", "public", "independent"},
            "breach": {"breach", "violation", "default"},
            "remedies": {"remedy", "remedies", "injunction", "injunctive"},
        }
        if query_terms & mapped_terms.get(clause_type, set()):
            return 0.08
        return 0.0

    def _document_scoring_text(self, document: str, metadata: DocumentMetadata) -> str:
        return " ".join(
            part
            for part in [
                metadata.title or "",
                metadata.source_file,
                metadata.authority,
                " ".join(metadata.tags),
                document,
            ]
            if part
        )

    def _metadata_bonus(self, query: str, metadata: DocumentMetadata) -> float:
        query_terms = set(self._query_terms(query))
        if not query_terms:
            return 0.0

        metadata_text = self._document_scoring_text("", metadata)
        metadata_terms = set(self._query_terms(metadata_text))
        overlap = len(query_terms & metadata_terms) / max(1, len(query_terms))
        return min(0.18, 0.18 * overlap)

    def _authority_domain_bonus(self, query: str, metadata: DocumentMetadata) -> float:
        query_terms = set(self._query_terms(query))
        authority_terms = {
            "financial": {"financial", "finance", "revenue", "cash", "burn", "margin", "expense", "expenses", "metric", "metrics", "q4"},
            "management": {"manager", "management", "performance", "review", "process", "policy", "policies", "team"},
            "strategic": {"strategy", "strategic", "market", "expansion", "acquisition", "revenue", "target"},
            "public": {"company", "mission", "overview", "product", "public"},
            "employee": {"employee", "handbook", "benefit", "benefits", "leave", "conduct"},
            "engineering": {"engineering", "api", "deployment", "technical", "infrastructure"},
            "legal": {"legal", "nda", "confidentiality", "agreement", "clause", "termination"},
        }
        terms = authority_terms.get(metadata.authority, set())
        if not terms or not query_terms:
            return 0.0
        overlap = len(query_terms & terms)
        if overlap == 0:
            return 0.0
        return min(0.22, 0.08 * overlap)
