"""Local prototype authentication for pre-provisioned, opaque bearer credentials."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from config import ROLES_CONFIG

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
ENTRA_ORIGIN = "https://127.0.0.1:3030"
SESSION_COOKIE = "__Host-grag-session"


@dataclass(frozen=True)
class Principal:
    subject: str
    role: str


class Credential(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    subject: str = Field(pattern=r"^demo-[a-z0-9-]{1,32}$")
    role: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    expires_at: int


_credentials = TypeAdapter(list[Credential])


def _unauthenticated() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="Valid bearer authentication is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def trusted_entra_edge(request: Request) -> bool:
    return (getattr(request.app.state, "entra_enabled", False)
            and request.headers.getlist("x-governed-tls") == ["https"])


def require_same_origin(request: Request) -> None:
    if (request.headers.getlist("origin") != [ENTRA_ORIGIN]
            or request.headers.getlist("x-governed-csrf") != ["same-origin"]
            or request.headers.getlist("sec-fetch-site") not in ([], ["same-origin"])):
        raise HTTPException(403, "Request origin rejected.")


def require_principal(request: Request) -> Principal:
    from enterprise.catalog import Catalog, active

    values = request.headers.getlist("authorization")
    cookie = request.cookies.get(SESSION_COOKIE) if trusted_entra_edge(request) else None
    if cookie is not None:
        if values or not active() or not TOKEN_PATTERN.fullmatch(cookie):
            raise _unauthenticated()
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            require_same_origin(request)
        digest = hashlib.sha256(cookie.encode("ascii")).hexdigest()
        tags = request.headers.getlist("x-governed-session")
        if not tags and request.method == "GET" and request.url.path == "/session":
            pass  # Bootstrap returns the session tag for subsequent browser requests.
        elif len(tags) != 1 or not tags[0].isascii() or not secrets.compare_digest(tags[0], digest[:24]):
            raise _unauthenticated()
        actor = Catalog().authenticate(digest)
        if actor is None:
            raise _unauthenticated()
        request.state.entra_cookie = True
        return actor

    if len(values) != 1:
        raise _unauthenticated()
    scheme, _, token = values[0].partition(" ")
    if scheme.lower() != "bearer" or not TOKEN_PATTERN.fullmatch(token):
        raise _unauthenticated()

    if active():
        digest = hashlib.sha256(token.encode("ascii")).hexdigest()
        actor = Catalog().authenticate(digest)
        if actor is None:
            raise _unauthenticated()
        return actor

    registry = os.getenv("GOVERNED_RAG_IDENTITY_FILE")
    if not registry:
        raise _unauthenticated()
    try:
        credentials = _credentials.validate_json(Path(registry).read_bytes())
    except (OSError, ValidationError):
        raise _unauthenticated() from None

    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    matches = [entry for entry in credentials if secrets.compare_digest(digest, entry.sha256)]
    if len(matches) != 1:
        raise _unauthenticated()
    entry = matches[0]
    if entry.expires_at <= time.time() or entry.role not in ROLES_CONFIG["roles"]:
        raise _unauthenticated()
    return Principal(entry.subject, entry.role)


Authenticated = Annotated[Principal, Depends(require_principal)]


def require_admin(principal: Authenticated) -> None:
    if principal.role != "admin":
        raise HTTPException(status_code=403, detail="Operation not permitted.")
