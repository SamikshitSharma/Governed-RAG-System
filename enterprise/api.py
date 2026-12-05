"""Mode-gated administrative routes and guarded one-frame query release."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import sqlite3
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from api.auth import Authenticated
from audit_logger import AuditLogger
from models import DecisionType
from enterprise.catalog import Catalog, MAX_BYTES, Rejected, Source, active

router = APIRouter()
MAX_BODY = (MAX_BYTES * 4 // 3) + 4_096


class Mutation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    operation: Literal["create", "replace", "reclassify", "delete"]
    document_id: str | None = None
    version_id: str | None = None
    filename: str | None = None
    title: str | None = None
    authority: str | None = None
    scope: str | None = None
    effective: str | None = None
    expires: str | None = None
    content_b64: str | None = None


def profile():
    if not active():
        raise HTTPException(404, "Operation unavailable in this profile.")
    return Catalog()


def to_http(exc):
    if isinstance(exc, Rejected):
        return HTTPException(exc.status, exc.reason)
    return HTTPException(503, "catalog-unavailable")


async def bounded_body(request):
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
        raise Rejected(415, "json-upload-required")
    body = bytearray()
    async with asyncio.timeout(3):
        async for block in request.stream():
            if len(body) + len(block) > MAX_BODY:
                raise Rejected(413, "request-size-limit")
            body.extend(block)
    return body


def mutation_source(payload):
    if payload.operation not in {"create", "replace"}:
        if any(getattr(payload, key) is not None for key in
               ("filename", "title", "scope", "effective", "expires", "content_b64")):
            raise Rejected(422, "unexpected-mutation-fields")
        if (payload.operation == "delete") != (payload.authority is None):
            raise Rejected(422, "invalid-classification-field")
        return None
    try:
        raw = base64.b64decode(payload.content_b64 or "", validate=True)
    except (ValueError, binascii.Error):
        raise Rejected(422, "invalid-upload-encoding") from None
    return Source(payload.filename or "", payload.title or "", payload.authority or "",
                  payload.scope or "operator-synthetic", payload.effective or datetime.now(timezone.utc).date().isoformat(),
                  payload.expires, raw)


def inventory_snapshot(actor):
    try:
        return profile().inventory_snapshot(actor)
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None


@router.get("/catalog")
def inventory(actor: Authenticated):
    generation, rows = inventory_snapshot(actor)
    return CatalogRead(actor, generation, {"documents": rows})


@router.post("/catalog")
async def mutate_endpoint(request: Request, actor: Authenticated):
    catalog = profile()
    request_id = request.state.request_id
    if actor.role != "admin":
        try:
            await run_in_threadpool(catalog.audit_denied_mutation, actor, request_id)
        except sqlite3.Error:
            # Auditing is best effort here. A locked or unavailable catalog still denies the request.
            pass
        raise HTTPException(403, "operation-not-permitted")
    action = "invalid-request"
    try:
        await run_in_threadpool(catalog.rate, actor, "mutation", 8, 20)
        payload = Mutation.model_validate_json(await bounded_body(request))
        action = payload.operation
        source = mutation_source(payload)
    except (Rejected, ValidationError, TimeoutError) as error:
        safe = error if isinstance(error, Rejected) else Rejected(
            408 if isinstance(error, TimeoutError) else 422, "invalid-or-incomplete-upload")
        if safe.status == 429:
            raise to_http(safe) from None

        def rejected():
            with catalog.transaction(write=True) as db:
                catalog.audit(db, actor.subject, actor.role, request_id, action,
                              result="rejected", reason=safe.reason)
        try:
            await run_in_threadpool(rejected)
        except sqlite3.Error as exc:
            raise to_http(exc) from None
        raise to_http(safe) from None
    try:
        return await run_in_threadpool(catalog.mutate, actor, payload.operation, request_id,
                                      doc=payload.document_id, version=payload.version_id,
                                      source=source, authority=payload.authority)
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None


@router.get("/catalog-audit")
def audit_endpoint(actor: Authenticated):
    try:
        return CatalogRead(actor, None, {"events": profile().review_mutations(actor)})
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None


@router.get("/catalog-history")
def history_endpoint(actor: Authenticated, document_id: Annotated[str, Query(pattern=r"^[a-f0-9]{32}$")]):
    try:
        generation, payload = profile().version_history(actor, document_id)
        return CatalogRead(actor, generation, payload)
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None


@router.get("/catalog-citation")
def citation_endpoint(actor: Authenticated, chunk_id: Annotated[str, Query(pattern=r"^[a-f0-9]{32}_[a-f0-9]{32}_[0-9]{3}$")]):
    try:
        generation, payload = profile().citation(actor, chunk_id)
        return CatalogRead(actor, generation, payload)
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None


@router.post("/session-revoke")
def sign_out(request: Request, actor: Authenticated):
    try:
        profile().revoke(actor.subject, digest=actor.session_digest, request_id=request.state.request_id)
        return {"status": "revoked"}
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None


def events(*items):
    return "".join("data: " + json.dumps(item, ensure_ascii=False) + "\n\n" for item in items)


async def send_current(actor, generation, send_response, scope, receive, send):
    try:
        conn = await run_in_threadpool(Catalog().release_lock, actor, generation)
    except (Rejected, sqlite3.Error):
        return False
    try:
        async with asyncio.timeout(1):
            await send_response(scope, receive, send)
    finally:
        conn.close()
    return True


class CatalogRead(JSONResponse):
    def __init__(self, actor, generation, payload):
        self.actor, self.generation = actor, generation
        super().__init__(payload, headers={"Cache-Control": "no-store"})

    async def __call__(self, scope, receive, send):
        if not await send_current(self.actor, self.generation, super().__call__, scope, receive, send):
            changed = JSONResponse({"detail": "catalog-view-changed"}, status_code=409,
                                   headers={"Cache-Control": "no-store"})
            await changed(scope, receive, send)


class GuardedEvents(Response):
    """Serialize a single bounded ASGI body handoff against catalog mutations/revocations."""

    media_type = "text/event-stream"

    def __init__(self, actor, response, generation, withheld):
        self.actor = actor
        self.result = response
        self.generation = generation
        safe_governance = {k: v for k, v in response.pipeline_stages["release"].items()
                           if k not in {"provider_usage", "provider_calls"}}
        if actor.role not in {"admin", "auditor"}:
            for key in ("hosted_lifecycle", "hosted_timings", "hosted_elapsed_ms", "repair_attempts", "prompt_version"):
                safe_governance.pop(key, None)
            timing = safe_governance["timings_ms"].get("total")
            safe_governance["timings_ms"] = {"total": timing} if timing is not None else {}
        if response.final_decision == DecisionType.ANSWER:
            body = events(
                {"type": "chunk", "content": response.response_text},
                {"type": "complete", "decision": "answer", "reason_code": response.reason_code,
                 "query_id": response.query_id, "governance": safe_governance,
                 "retrieval_metadata": response.source_traces},
            )
        else:
            body = events(withheld(response) | {"governance": safe_governance})
        if len(body.encode()) > 32 * 1024:
            raise Rejected(503, "response-size-limit")
        super().__init__(body, headers={"Cache-Control": "no-store"})

    async def __call__(self, scope, receive, send):
        if not await send_current(self.actor, self.generation, super().__call__, scope, receive, send):
            # The withheld response contains no source identities, draft or previous decision.
            safe = {"type": "refusal", "decision": "refuse", "reason_code": "query-snapshot-invalidated",
                    "reason": "Access or the active catalog changed while the query was running.",
                    "governance": {"lifecycle": {"release": "failed"}, "timings_ms": {},
                                   "evidence_status": "not_run", "conflict_status": "not_run",
                                   "verification_status": "not_run", "inference_backend": None}}
            await Response(events(safe), media_type=self.media_type,
                           headers={"Cache-Control": "no-store"})(scope, receive, send)
            return
        await run_in_threadpool(AuditLogger().log_rag_response, self.result)


async def guarded_query(request, actor, payload, withheld):
    catalog = profile()
    try:
        await run_in_threadpool(catalog.rate, actor, "query", 12, 36)
        from enterprise.runtime import execute
        response, generation = await run_in_threadpool(
            execute, payload.question, actor, None,
            request.headers.get("x-synthetic-research") == "confirmed",
        )
        return GuardedEvents(actor, response, generation, withheld)
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None
