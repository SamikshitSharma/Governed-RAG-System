from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
import re
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from api.auth import require_admin
from config import ROLES_CONFIG
from ingest import ingest_document_file
from vector_store import VectorStore

def require_mutable_profile() -> None:
    if os.environ.get("OP07_MODE") == "semantic" or os.getenv("GOVERNED_RAG_PROFILE") in {"operation08", "synthetic-demo"}:
        raise HTTPException(status_code=403, detail="The development corpus is immutable.")


router = APIRouter(tags=["ingest"], dependencies=[Depends(require_admin), Depends(require_mutable_profile)])
SUPPORTED_SUFFIXES = {".pdf", ".docx", ".txt"}


MAX_UPLOAD = 2 * 1024 * 1024


class IngestResponse(BaseModel):
    status: str
    doc_id: str
    chunks_created: int
    batch_id: str


class DeleteIngestResponse(BaseModel):
    status: str
    doc_id: str


def _require_authority(value: object) -> str:
    if not isinstance(value, str) or value not in ROLES_CONFIG["authorities"]:
        raise HTTPException(status_code=400, detail="Specify a recognized document authority.")
    return value


def _guess_suffix(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Use PDF, DOCX, or TXT.",
        )
    return suffix


def _persist_temp_document(file_bytes: bytes, suffix: str) -> Path:
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
        handle.write(file_bytes)
        return Path(handle.name)


@router.post("/ingest", response_model=IngestResponse)
async def ingest_document(request: Request) -> IngestResponse:
    temp_path: Path | None = None
    try:
        content_type = request.headers.get("content-type", "").lower()
        if "application/json" in content_type:
            raise HTTPException(status_code=400, detail="URL import is disabled. Upload a local synthetic document.")
        if "multipart/form-data" not in content_type:
            raise HTTPException(status_code=400, detail="Provide a file upload.")
        length = request.headers.get("content-length", "")
        if not length.isascii() or not length.isdecimal() or len(length) > 9 or int(length) > MAX_UPLOAD + 16384:
            raise HTTPException(status_code=413, detail="Use a file of 2 MiB or less.")
        async with request.form(max_files=1, max_fields=2, max_part_size=2048) as form:
            upload = form.get("file")
            if not isinstance(upload, UploadFile):
                raise HTTPException(status_code=400, detail="Provide a file upload.")
            authority = _require_authority(form.get("authority"))
            document_name = Path((upload.filename or "").replace("\\", "/")).name
            suffix = _guess_suffix(document_name)
            file_bytes = await upload.read(MAX_UPLOAD + 1)
        if not file_bytes or len(file_bytes) > MAX_UPLOAD:
            raise HTTPException(status_code=400, detail="Provide a nonempty file of 2 MiB or less.")
        profile = "generic"

        if suffix == ".pdf":
            if authority != "legal":
                raise HTTPException(status_code=400, detail="NDA PDF documents require legal authority.")
            profile = "nda"

        temp_path = _persist_temp_document(file_bytes, suffix)
        summary = await run_in_threadpool(
            ingest_document_file, temp_path,
            clear_existing=False,
            profile=profile,
            document_type="NDA" if profile == "nda" else None,
            sensitivity_level="high" if profile == "nda" else None,
            document_name=document_name,
            source_path_override=document_name,
            authority_override=authority,
        )
        return IngestResponse(
            status="success",
            doc_id=str(summary["doc_id"]),
            chunks_created=int(summary["chunk_count"]),
            batch_id=str(summary["batch_id"]),
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid document import.") from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Document ingestion failed.",
        ) from exc
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink(missing_ok=True)


@router.delete("/ingest/{doc_id}", response_model=DeleteIngestResponse)
async def delete_document(doc_id: str) -> DeleteIngestResponse:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", doc_id):
        raise HTTPException(status_code=400, detail="Invalid document ID.")
    await run_in_threadpool(lambda: VectorStore().delete_document(doc_id))
    return DeleteIngestResponse(status="deleted", doc_id=doc_id)
