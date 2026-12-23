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
from authorization import CONFIGURATION_VERSION, POLICY_VERSION
from models import DecisionType
from enterprise.catalog import Catalog, MAX_BYTES, Rejected, Source, active
from enterprise.public_corpus import provenance_detail, publication_revision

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


def date_basis(rows):
    """Label each visible version's date: a stated effective date, or a GOV.UK publication revision (provenance).

    Version rows are immutable, so reading their server-assigned source_version after the snapshot cannot mix
    states; CatalogRead still withholds the response if the catalog generation changed meanwhile.
    """
    ids = sorted({row["version_id"] for row in rows})
    labels = {}
    with profile().transaction() as db:
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            labels.update((row[0], row[1]) for row in db.execute(
                f"SELECT id,source_version FROM versions WHERE id IN ({','.join('?' * len(batch))})",
                batch))
    for row in rows:
        revision = publication_revision(row["effective"], labels.get(row["version_id"]), row["provenance"])
        row["date_basis"] = "publication_revision" if revision else "effective"
        row["provenance_detail"] = provenance_detail(row["provenance"], row["authority"])
    return rows


@router.get("/catalog")
def inventory(actor: Authenticated):
    generation, rows = inventory_snapshot(actor)
    try:
        rows = date_basis(rows)
    except sqlite3.Error as exc:
        raise to_http(exc) from None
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
        return CatalogRead(actor, *profile().review_mutations(actor))
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None


@router.get("/decision-audit")
def decisions_endpoint(actor: Authenticated):
    try:
        return CatalogRead(actor, *profile().review_decisions(actor))
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None


@router.get("/catalog-history")
def history_endpoint(actor: Authenticated, document_id: Annotated[str, Query(pattern=r"^[a-f0-9]{32}$")]):
    try:
        generation, payload = profile().version_history(actor, document_id)
        payload["versions"] = date_basis(payload["versions"])
        return CatalogRead(actor, generation, payload)
    except (Rejected, sqlite3.Error) as exc:
        raise to_http(exc) from None


@router.get("/catalog-citation")
def citation_endpoint(actor: Authenticated, chunk_id: Annotated[str, Query(pattern=r"^[a-f0-9]{32}_[a-f0-9]{32}_[0-9]{3}$")]):
    try:
        generation, payload = profile().citation(actor, chunk_id)
        payload["provenance_detail"] = provenance_detail(payload["provenance"], payload["authority"])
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
    """Send only while the actor and generation are current. Raises before anything is sent if they are not."""
    conn = await run_in_threadpool(Catalog().release_lock, actor, generation)
    try:
        async with asyncio.timeout(1):
            await send_response(scope, receive, send)
    finally:
        conn.close()


class CatalogRead(JSONResponse):
    def __init__(self, actor, generation, payload):
        self.actor, self.generation = actor, generation
        super().__init__(payload, headers={"Cache-Control": "no-store"})

    async def __call__(self, scope, receive, send):
        try:
            await send_current(self.actor, self.generation, super().__call__, scope, receive, send)
        except (Rejected, sqlite3.Error):
            changed = JSONResponse({"detail": "catalog-view-changed"}, status_code=409,
                                   headers={"Cache-Control": "no-store"})
            await changed(scope, receive, send)


class GuardedEvents(Response):
    """Record the decision durably, then serialize one bounded ASGI body handoff against mutations and revocations.

    Nothing is sent until the record of the decision that the body carries is committed. If the record or
    the final check fails, the client gets a 503 that holds no part of the decision. No catalog lock is held between the
    commit and the handoff, so the handoff checks the session and generation again.
    """

    media_type = "text/event-stream"

    def __init__(self, actor, response, generation, withheld):
        self.actor = actor
        self.generation = generation
        answered = response.final_decision == DecisionType.ANSWER
        self.record = {
            "query_id": response.query_id, "decision": response.final_decision.value, "reason_code": response.reason_code,
            "policy_version": POLICY_VERSION,
            "configuration_version": response.pipeline_stages["release"].get("configuration_version", CONFIGURATION_VERSION),
            "evidence": [source["chunk_id"] for source in response.source_traces] if answered else []}
        safe_governance = {k: v for k, v in response.pipeline_stages["release"].items()
                           if k not in {"provider_usage", "provider_calls"}}
        if actor.role not in {"admin", "auditor"}:
            for key in ("hosted_lifecycle", "hosted_timings", "hosted_elapsed_ms", "repair_attempts", "prompt_version"):
                safe_governance.pop(key, None)
            timing = safe_governance["timings_ms"].get("total")
            safe_governance["timings_ms"] = {"total": timing} if timing is not None else {}
        if answered:
            body = events(
                {"type": "chunk", "content": response.response_text},
                {"type": "complete", "decision": "answer", "reason_code": response.reason_code,
                 "query_id": response.query_id, "governance": safe_governance,
                 # Same diagnostic fields as the standard serializer and withheld events; null means unmeasured.
                 "risk": None if response.governance_decision.risk_level is None
                 else response.governance_decision.risk_level.value,
                 "trust_score": response.trust_score, "faithfulness_score": response.faithfulness_score,
                 "retrieval_metadata": response.source_traces},
            )
        else:
            body = events(withheld(response) | {"governance": safe_governance})
        if len(body.encode()) > 32 * 1024:
            raise Rejected(503, "response-size-limit")
        super().__init__(body, headers={"Cache-Control": "no-store"})

    async def __call__(self, scope, receive, send):
        try:
            try:
                await self.save(self.record)
                await send_current(self.actor, self.generation, super().__call__, scope, receive, send)
                return
            except Rejected as changed:
                if changed.status != 409:
                    raise
            await self.save(self.record | {"decision": "refuse", "reason_code": "query-snapshot-invalidated",
                                           "evidence": []}, event="invalidated")
        except (Rejected, sqlite3.Error) as failure:
            await JSONResponse({"detail": "decision-release-unavailable"}, status_code=503,
                               headers={"Cache-Control": "no-store"})(scope, receive, send)
            print(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "event": "decision_withheld",
                              "error_type": type(failure).__name__, "query_id": self.record["query_id"]}), flush=True)
            return
        # The withheld response contains no source identities, draft or previous decision.
        safe = {"type": "refusal", "decision": "refuse", "reason_code": "query-snapshot-invalidated",
                "reason": "Access or the active catalog changed while the query was running.",
                # Same measurement contract as other terminal events; null because nothing is released.
                "risk": None, "trust_score": None, "faithfulness_score": None,
                "governance": {"lifecycle": {"release": "failed"}, "timings_ms": {},
                               "evidence_status": "not_run", "conflict_status": "not_run",
                               "verification_status": "not_run", "inference_backend": None,
                               "completeness": {"status": "refused", "basis": None, "message": None,
                                                "omissions": [], "sources": [], "more_sources": 0}}}
        await Response(events(safe), media_type=self.media_type,
                       headers={"Cache-Control": "no-store"})(scope, receive, send)

    async def save(self, record, **event):
        await run_in_threadpool(lambda: Catalog().record_decision(self.actor, self.generation, record, **event))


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
