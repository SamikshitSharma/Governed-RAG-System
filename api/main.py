from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncIterator

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import run_in_threadpool

from api import research
from enterprise import api as enterprise_api
from experiments.corpus import DATA as SYNTHETIC_DATA, SyntheticStore, corpus_chunks, demo_active, read, validate_index
from enterprise.catalog import Catalog, Rejected, active as enterprise_active
from enterprise.hosting import enabled as enterprise_hosted_enabled
from answer_generator import AnswerGenerator
from modern_rag import runtime as modern
from api.auth import Authenticated, Principal, trusted_entra_edge
from config import BASE_DIR, EMBEDDING_BACKEND, RAW_DOCUMENTS_DIR, RELEASE_MODE, ensure_directories
from models import DecisionType, RAGResponse
from query import run_query
from vector_store import VectorStore


if not RELEASE_MODE:
    from dotenv import load_dotenv

    load_dotenv()
    ensure_directories()

_vector_store_ready_task: asyncio.Task[None] | None = None


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_dumps(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _log_json(payload: dict[str, object]) -> None:
    print(_json_dumps(payload), file=sys.stdout, flush=True)


def _legacy_store() -> VectorStore:
    return SyntheticStore() if demo_active() else VectorStore()


def _initialize_vector_store() -> None:
    if EMBEDDING_BACKEND != "local":
        raise RuntimeError("Use Operation 07 semantic mode for metered provider embeddings.")
    if enterprise_active():
        Catalog().initialize()
        if enterprise_hosted_enabled():
            from modern_rag.providers import prewarm_sdks
            _log_json({"event": "enterprise_hosted_sdk_startup", **prewarm_sdks()})
        return
    if modern.active():
        modern.index()
        if modern.provider_enabled():
            from modern_rag.providers import prewarm_sdks
            _log_json({"event": "op07_sdk_startup", **prewarm_sdks()})
        if not (modern.FALLBACK_STORE / "synthetic-inventory.json").is_file():
            raise RuntimeError("Prepare the isolated Operation 07 fallback index before startup.")
        return
    vector_store = _legacy_store()
    if demo_active():
        validate_index(vector_store, corpus_chunks(read(SYNTHETIC_DATA / "corpus-v1.json")))
        return
    authority_counts = vector_store.get_authority_counts()
    raw_documents = [path for path in RAW_DOCUMENTS_DIR.iterdir() if path.is_file()]
    has_public_corpus = any(
        authority in authority_counts
        for authority in ("public", "employee", "engineering", "management", "executive", "financial", "strategic")
    )
    if raw_documents and not has_public_corpus:
        from ingest import ingest_documents as ingest_raw_documents

        seed_summary = ingest_raw_documents(clear_existing=False)
        _log_json(
            {
                "timestamp": _utc_timestamp(),
                "event": "sample_corpus_seeded",
                "processed_files": seed_summary["processed_files"],
                "chunk_count": seed_summary["chunk_count"],
                "collection_name": seed_summary["collection_name"],
            }
        )
        vector_store = VectorStore()
        authority_counts = vector_store.get_authority_counts()

    vector_stats = vector_store.get_collection_stats()
    _log_json(
        {
            "timestamp": _utc_timestamp(),
            "event": "vector_store_ready",
            "backend": vector_stats["backend"],
            "collection_name": vector_stats["collection_name"],
            "total_chunks": vector_stats["total_chunks"],
            "authority_counts": authority_counts,
        }
    )


async def _wait_for_vector_store_ready() -> None:
    if _vector_store_ready_task is not None:
        await asyncio.shield(_vector_store_ready_task)


def _chunk_text(text: str, chunk_size: int = 320) -> list[str]:
    normalized = text.strip()
    if not normalized:
        return [""]

    paragraphs = [part.strip() for part in normalized.split("\n\n") if part.strip()]
    if not paragraphs:
        paragraphs = [normalized]

    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        candidate = paragraph if not current else f"{current}\n\n{paragraph}"
        if len(candidate) <= chunk_size:
            current = candidate
            continue

        if current:
            chunks.append(current)
            current = ""

        remainder = paragraph
        while len(remainder) > chunk_size:
            split_at = remainder.rfind(" ", 0, chunk_size)
            if split_at <= 0:
                split_at = chunk_size
            chunks.append(remainder[:split_at].strip())
            remainder = remainder[split_at:].strip()
        current = remainder

    if current:
        chunks.append(current)

    return chunks or [normalized]


def _format_source_label(source_trace: dict[str, object]) -> str:
    document_name = str(source_trace.get("document_name") or "Unknown document")
    parts = []
    clause_type = source_trace.get("clause_type")
    page_number = source_trace.get("page_number")
    if clause_type:
        parts.append(str(clause_type).replace("_", " "))
    if page_number:
        parts.append(f"p. {page_number}")
    return f"{document_name} ({', '.join(parts)})" if parts else document_name


def _public_governance(response: RAGResponse) -> dict:
    return {key: value for key, value in response.pipeline_stages["release"].items() if key not in {"provider_usage", "provider_calls"}}


def _risk(response: RAGResponse) -> str | None:
    level = response.governance_decision.risk_level
    return level.value if level is not None else None


def _withheld_payload(response: RAGResponse) -> dict[str, object]:
    return {
        "type": "flag" if response.final_decision == DecisionType.FLAG else "refusal",
        "query_id": response.query_id,
        "decision": response.final_decision.value,
        "reason_code": response.reason_code,
        "reason": response.response_text,
        "governance": _public_governance(response),
        "risk": _risk(response),
        "trust_score": response.trust_score,
        "faithfulness_score": response.faithfulness_score,
        "refusal_reason": response.reason_code,
    }


def _completion_payload(response: RAGResponse) -> dict[str, object]:
    return {
        "type": "complete",
        "query_id": response.query_id,
        "decision": response.final_decision.value,
        "reason_code": response.reason_code,
        "governance": _public_governance(response),
        "risk": _risk(response),
        "sources": [_format_source_label(source) for source in response.source_traces],
        "trust_score": response.trust_score,
        "faithfulness_score": response.faithfulness_score,
        "refusal_reason": None,
        "retrieval_metadata": response.source_traces,
    }


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global _vector_store_ready_task
    ensure_directories()
    _log_json(
        {
            "timestamp": _utc_timestamp(),
            "event": "startup",
            "service": "governed-rag-api",
        }
    )
    # Opening the catalog is quick, and a failure must stop the start: a failed background task would fail every
    # later request while /health still reported a working service.
    if RELEASE_MODE or demo_active() or enterprise_active():
        _vector_store_ready_task = None
        await run_in_threadpool(_initialize_vector_store)
    else:
        _vector_store_ready_task = asyncio.create_task(run_in_threadpool(_initialize_vector_store))
    try:
        yield
    finally:
        if _vector_store_ready_task is not None and not _vector_store_ready_task.done():
            _vector_store_ready_task.cancel()
    _log_json(
        {
            "timestamp": _utc_timestamp(),
            "event": "shutdown",
            "service": "governed-rag-api",
        }
    )


app = FastAPI(
    title="Governed RAG API",
    version="1.0.0",
    lifespan=lifespan,
)

if not RELEASE_MODE:
    from api import ingest

    app.include_router(ingest.router)
app.include_router(research.router)
app.include_router(enterprise_api.router)


class QueryRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    question: str = Field(..., min_length=1, max_length=4000)


class StatusResponse(BaseModel):
    status: str


class DocumentsResponse(BaseModel):
    documents: list[str]


class VectorStatsResponse(BaseModel):
    backend: str
    total_chunks: int


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, __: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "Invalid request fields."})


@app.exception_handler(sqlite3.Error)
@app.exception_handler(Rejected)
async def catalog_unavailable(request: Request, exc: Exception) -> JSONResponse:
    """A catalog fault outside a route's own handling, such as while authenticating, is a controlled refusal."""
    _log_json({"timestamp": _utc_timestamp(), "event": "catalog_unavailable", "error_type": type(exc).__name__,
               "request_id": request.state.request_id})
    refusal = enterprise_api.to_http(exc)
    return JSONResponse(status_code=refusal.status_code, content={"detail": refusal.detail})


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    started = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception as exc:
        _log_json({
            "timestamp": _utc_timestamp(),
            "event": "request_failed",
            "request_id": request_id,
            "error_type": type(exc).__name__,
        })
        response = JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "request_id": request_id},
        )

    response.headers["X-Request-ID"] = request_id
    response.headers["Cache-Control"] = "no-store"
    _log_json({
        "timestamp": _utc_timestamp(),
        "event": "request",
        "request_id": request_id,
        "method": request.method,
        "status_code": response.status_code,
        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
    })
    return response


async def _stream_query_events(
    request: Request, payload: QueryRequest, principal: Principal
) -> AsyncIterator[dict[str, str]]:
    request_id = request.state.request_id

    yield {
        "event": "message",
        "data": _json_dumps(
            {
                "type": "status",
                "status": "processing",
                "lifecycle": {"identity": "passed"},
                "request_id": request_id,
            }
        ),
    }

    try:
        await _wait_for_vector_store_ready()
        if modern.active():
            response = await run_in_threadpool(modern.execute, payload.question, principal.subject, principal.role)
        else:
            response = await run_in_threadpool(
                run_query, payload.question, principal.subject, principal.role,
                generator=AnswerGenerator(governed=True),
                store=_legacy_store() if demo_active() else None,
            )
    except Exception as exc:
        _log_json(
            {
                "timestamp": _utc_timestamp(),
                "event": "query_failed",
                "request_id": request_id,
                "error_type": type(exc).__name__,
            }
        )
        yield {
            "event": "message",
            "data": _json_dumps(
                {
                    "type": "error",
                    "message": "Query execution failed.",
                    "request_id": request_id,
                }
            ),
        }
        return

    _log_json(
        {
            "timestamp": _utc_timestamp(),
            "event": "query_completed",
            "request_id": request_id,
            "query_id": response.query_id,
            "final_decision": response.final_decision.value,
            "risk": _risk(response),
            "latency_ms": round(response.total_latency_ms, 2),
        }
    )

    if response.final_decision != DecisionType.ANSWER:
        yield {
            "event": "message",
            "data": _json_dumps(_withheld_payload(response)),
        }
        return

    for index, chunk in enumerate(_chunk_text(response.response_text)):
        if await request.is_disconnected():
            return
        yield {
            "event": "message",
            "data": _json_dumps(
                {
                    "type": "chunk",
                    "index": index,
                    "content": chunk,
                    "query_id": response.query_id,
                }
            ),
        }
        await asyncio.sleep(0)

    if await request.is_disconnected():
        return

    yield {
        "event": "message",
        "data": _json_dumps(_completion_payload(response)),
    }


@app.post("/query")
async def query_endpoint(
    payload: QueryRequest, request: Request, principal: Authenticated
):
    if enterprise_active():
        await _wait_for_vector_store_ready()
        return await enterprise_api.guarded_query(request, principal, payload, _withheld_payload)
    return EventSourceResponse(
        _stream_query_events(request, payload, principal),
        ping=15,
        headers={
            "Cache-Control": "no-cache",
            "X-Request-ID": request.state.request_id,
        },
    )


@app.get("/health", response_model=StatusResponse)
async def health_endpoint() -> StatusResponse:
    return StatusResponse(status="ok")


@app.get("/identity-mode")
async def identity_mode(request: Request):
    return {"enabled": bool(trusted_entra_edge(request))}


@app.get("/session")
async def session_endpoint(request: Request, principal: Authenticated):
    if enterprise_active():
        identity = {"role": principal.role, "subject": principal.subject, "can_revoke": True}
        if getattr(request.state, "entra_cookie", False):
            identity["session_tag"] = principal.session_digest[:24]
        return enterprise_api.CatalogRead(principal, None, identity)
    return {"role": principal.role}


def _system(principal: Principal) -> dict:
    if enterprise_active():
        from enterprise.runtime import system as enterprise_system
        return enterprise_system(principal)
    if modern.active():
        return {**modern.system(), "research_access": principal.role in research.ROLES}
    store = _legacy_store()
    corpus = store.persist_directory / "synthetic-inventory.json"
    version = "original-synthetic" if store.persist_directory.resolve() == BASE_DIR / "vector_db" else "unknown"
    if corpus.is_file():
        try:
            value = json.loads(corpus.read_bytes())["version"]
            if isinstance(value, str) and value == "alder-circuit-corpus-v1.0.0":
                version = value
        except (OSError, ValueError, KeyError):
            version = "unknown"
    return {
        "profile": "synthetic-demo" if demo_active() else "original",
        "configured_vector_store": store.backend,
        "vector_store": store.backend,
        "learned_index": None,
        "local_fallback": "signed-token-hash-v1",
        "embedding_model": "signed-token-hash-v1",
        "provider_status": "disabled",
        "verification_backend": "local-exact",
        "corpus": version,
        "configured_inference": "local-extractive",
        "research_access": principal.role in research.ROLES,
        "admin": principal.role == "admin" and not demo_active(),
    }


@app.get("/system")
async def system_endpoint(principal: Authenticated):
    await _wait_for_vector_store_ready()
    details = await run_in_threadpool(_system, principal)
    if enterprise_active():
        return enterprise_api.CatalogRead(principal, details["catalog_generation"], details)
    return details


def _authorized_inventory(role: str) -> tuple[list[str], int]:
    if modern.active():
        return modern.inventory(role)
    return _legacy_store().authorized_inventory(role)


@app.get("/documents", response_model=DocumentsResponse)
async def documents_endpoint(principal: Authenticated):
    await _wait_for_vector_store_ready()
    if enterprise_active():
        generation, inventory = await run_in_threadpool(enterprise_api.inventory_snapshot, principal)
        payload = DocumentsResponse(documents=[row["filename"] for row in inventory])
        return enterprise_api.CatalogRead(principal, generation, payload.model_dump())
    names, _ = await run_in_threadpool(_authorized_inventory, principal.role)
    return DocumentsResponse(documents=names)


@app.get("/vector-stats", response_model=VectorStatsResponse)
async def vector_stats_endpoint(principal: Authenticated):
    await _wait_for_vector_store_ready()
    if enterprise_active():
        generation, inventory = await run_in_threadpool(enterprise_api.inventory_snapshot, principal)
        count = sum(row["chunk_count"] for row in inventory)
        payload = VectorStatsResponse(backend="sqlite-catalog", total_chunks=count)
        return enterprise_api.CatalogRead(principal, generation, payload.model_dump())
    _, count = await run_in_threadpool(_authorized_inventory, principal.role)
    system = await run_in_threadpool(_system, principal)
    return VectorStatsResponse(backend=system["vector_store"], total_chunks=count)
