"""Synthetic evidence helpers shared by regression and loopback integration runs."""
from models import DocumentChunk, DocumentMetadata, RetrievedDocument

QUESTION = "What is the gauge limit?"
VALID = {"evidence_scope": "synthetic gauge A", "effective_from": "2020-01-01",
         "evidence_authority": "engineering approval"}
SERIES = {**VALID, "evidence_series": "gauge limit policy"}


def sample(doc_id: str, text: str, *, authority: str = "public", **extra) -> RetrievedDocument:
    chunk_id = f"{doc_id}_chunk_0000"
    metadata = DocumentMetadata(
        doc_id=doc_id, chunk_id=chunk_id, authority=authority, source_file=f"{doc_id}.txt",
        source_type="txt", chunk_index=0, char_count=len(text), allowed_roles=[authority, "admin"], extra=extra,
    )
    return RetrievedDocument(chunk_id, text, 0.99, metadata)


def seed_conflict(store) -> None:
    samples = [
        sample("op03-gauge-a", "Gauge limit: 10 kg", **SERIES, governance_version="a"),
        sample("op03-gauge-b", "Gauge limit: 12 kg", **SERIES, governance_version="b"),
    ]
    store.add_documents(
        [DocumentChunk(item.chunk_id, item.text, item.metadata) for item in samples],
        store.embedder.generate_embeddings_batch([item.text for item in samples]),
    )