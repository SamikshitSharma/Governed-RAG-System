"""Local Entra identity boundary with an explicit authorization-code exchange adapter."""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import time
from base64 import urlsafe_b64encode
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from threading import Lock
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from config import ROLES_CONFIG
from enterprise.catalog import Catalog, hash_bytes

_PROOF = re.compile(r"[A-Za-z0-9_-]{43}")
_MAX_PENDING = 128
_ATTEMPT_TTL = 300
_SESSION_TTL = 900
# OAuth leaves authorization code length unspecified. Keep a bounded local
# input limit without rejecting the longer codes issued by the live tenant.
_MAX_AUTHORIZATION_CODE = 8192
KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


class IdentityRejected(ValueError):
    """Stable error for callers that must avoid reflecting identity-provider data."""


def _uuid(value: object) -> str:
    if not isinstance(value, str) or len(value) != 36:
        raise IdentityRejected("Invalid identity identifier.")
    try:
        identifier = UUID(value)
    except ValueError:
        raise IdentityRejected("Invalid identity identifier.") from None
    if not identifier.int or str(identifier) != value.lower():
        raise IdentityRejected("Invalid identity identifier.")
    return str(identifier)


def _digest(value: str) -> str:
    return hash_bytes(value.encode("ascii"))


@dataclass(frozen=True)
class AuthorizationRequest:
    state: str = field(repr=False)
    browser_binding: str = field(repr=False)
    nonce: str = field(repr=False)
    code_challenge: str


@dataclass(frozen=True)
class BrokerSession:
    value: str = field(repr=False)
    expires: float


@dataclass(frozen=True)
class _Pending:
    browser_digest: str = field(repr=False)
    nonce: str = field(repr=False)
    verifier: str = field(repr=False)
    expires: float


class EntraIdentity:
    """Issue catalog sessions only through a configured single-tenant sign-in flow.

    The code exchange is composed by the caller. The existing API accepts the
    resulting opaque catalog token, and rejects an Entra ID token as a bearer.
    """

    def __init__(
        self,
        catalog: Catalog,
        tenant_id: str,
        client_id: str,
        redirect_uri: str,
        signing_keys: Mapping[str, RSAPublicKey] | Callable[[str], RSAPublicKey | None],
        exchange_code: Callable[[str, str, str], str],
        *,
        approved_objects: frozenset[str] | None = None,
    ):
        self.catalog = catalog
        self.tenant_id = _uuid(tenant_id)
        self.client_id = _uuid(client_id)
        self.issuer = f"https://login.microsoftonline.com/{self.tenant_id}/v2.0"
        if not isinstance(redirect_uri, str) or not redirect_uri.isascii() or not redirect_uri.isprintable() or " " in redirect_uri:
            raise ValueError("Use an exact HTTPS callback URI.")
        parsed = urlsplit(redirect_uri)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment or not parsed.path
                or parsed.port == 0 or "\\" in redirect_uri):
            raise ValueError("Use an exact HTTPS callback URI.")
        self.redirect_uri = redirect_uri
        if callable(signing_keys):
            self._signing_key = signing_keys
        else:
            keys = dict(signing_keys)
            if not keys or any(
                not isinstance(key_id, str) or not KEY_ID.fullmatch(key_id)
                or not isinstance(key, RSAPublicKey) or key.key_size < 2048
                for key_id, key in keys.items()
            ):
                raise ValueError("Configure trusted RSA public keys of at least 2048 bits.")
            self._signing_key = keys.get
        self._exchange_code = exchange_code
        self._approved_objects = approved_objects
        self._pending: dict[str, _Pending] = {}
        self._lock = Lock()
        with catalog.transaction(write=True) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS entra_subjects(
                    tenant_id TEXT NOT NULL, object_id TEXT NOT NULL,
                    subject TEXT NOT NULL UNIQUE REFERENCES principals(subject),
                    PRIMARY KEY(tenant_id, object_id)
                )"""
            )

    def bind_principal(self, object_id: str, subject: str) -> None:
        """Operator-only binding of one immutable account to an enabled local principal."""
        self.bind_principals({object_id: subject})

    def bind_principals(self, bindings: Mapping[str, str], *, skip_disabled: bool = False) -> int:
        """Reject conflicting or unavailable bindings without partially applying them.

        An account may be disabled after its binding was approved. With skip_disabled, that account does not stop the
        others: it gets no new binding, and sign-in stays closed for it because _issue checks the catalog each time.
        Conflicts are rejected for it too. Returns the number of skipped accounts.
        """
        skipped = 0
        try:
            with self.catalog.transaction(write=True) as db:
                for object_id, subject in bindings.items():
                    object_id = _uuid(object_id)
                    if self._allowed_subject(db, subject):
                        db.execute(
                            """INSERT INTO entra_subjects(tenant_id, object_id, subject) VALUES(?,?,?)
                               ON CONFLICT(tenant_id, object_id) DO NOTHING""",
                            (self.tenant_id, object_id, subject),
                        )
                    elif skip_disabled and self._allowed_subject(db, subject, enabled=False):
                        skipped += 1
                    else:
                        raise IdentityRejected("Principal is unavailable for federated sign-in.")
                    wanted = (self.tenant_id, object_id, subject)
                    if any(tuple(entry) != wanted for entry in db.execute(
                        """SELECT tenant_id, object_id, subject FROM entra_subjects
                           WHERE (tenant_id=? AND object_id=?) OR subject=?""", wanted,
                    )):
                        raise IdentityRejected("Identity binding already exists.")
        except sqlite3.IntegrityError:
            raise IdentityRejected("Identity binding already exists.") from None
        return skipped

    @staticmethod
    def _allowed_subject(db: sqlite3.Connection, subject: str, *, enabled: bool = True) -> bool:
        entry = db.execute(
            """SELECT p.role FROM principals p LEFT JOIN research_principals r USING(subject)
               WHERE p.subject=? AND p.enabled=? AND r.subject IS NULL""",
            (subject, enabled),
        ).fetchone()
        return bool(entry and entry["role"] in ROLES_CONFIG["roles"])

    def begin(self) -> AuthorizationRequest:
        state, binding, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(4))
        now = time.monotonic()
        with self._lock:
            self._pending = {key: entry for key, entry in self._pending.items() if entry.expires > now}
            if len(self._pending) >= _MAX_PENDING:
                raise IdentityRejected("Sign-in capacity reached. Try again later.")
            self._pending[_digest(state)] = _Pending(_digest(binding), nonce, verifier, now + _ATTEMPT_TTL)
        challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
        return AuthorizationRequest(state, binding, nonce, challenge.decode("ascii"))

    def complete(self, *, state: str, browser_binding: str, code: str) -> str:
        return self.complete_session(state=state, browser_binding=browser_binding, code=code).value

    def complete_session(self, *, state: str, browser_binding: str, code: str) -> BrokerSession:
        if (not isinstance(state, str) or not _PROOF.fullmatch(state)
                or not isinstance(browser_binding, str) or not _PROOF.fullmatch(browser_binding)
                or not isinstance(code, str) or not 1 <= len(code) <= _MAX_AUTHORIZATION_CODE
                or not code.isascii() or not code.isprintable() or " " in code):
            raise IdentityRejected("Invalid sign-in callback.")
        key = _digest(state)
        with self._lock:
            pending = self._pending.get(key)
            if (pending is None or pending.expires <= time.monotonic()
                    or not secrets.compare_digest(pending.browser_digest, _digest(browser_binding))):
                raise IdentityRejected("Invalid sign-in callback.")
            del self._pending[key]
        try:
            signed_token = self._exchange_code(code, pending.verifier, self.redirect_uri)
        except (OSError, ValueError, RuntimeError):
            raise IdentityRejected("Identity service unavailable.") from None
        if pending.expires <= time.monotonic():
            raise IdentityRejected("Sign-in attempt expired.")
        object_id, expires = self._validate(signed_token, pending.nonce)
        return self._issue(object_id, expires)

    def _validate(self, token: str, nonce: str) -> tuple[str, int]:
        if not isinstance(token, str) or not 1 <= len(token) <= 16_384:
            raise IdentityRejected("Invalid identity token.")
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if (header.get("alg") != "RS256" or header.get("typ") != "JWT"
                    or not isinstance(kid, str) or not KEY_ID.fullmatch(kid)
                    or {"crit", "jku", "jwk", "x5u"}.intersection(header)):
                raise IdentityRejected("Invalid identity token.")
            key = self._signing_key(kid)
            if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
                raise IdentityRejected("Invalid identity token.")
            claims = jwt.decode(
                token, key, algorithms=["RS256"],
                issuer=self.issuer, audience=self.client_id,
                options={"strict_aud": True,
                         "require": ["iss", "aud", "sub", "exp", "nbf", "iat", "tid", "oid", "nonce", "ver"]},
            )
            if (type(claims["exp"]) is not int or type(claims["nbf"]) is not int
                    or type(claims["iat"]) is not int or claims["exp"] <= max(claims["nbf"], claims["iat"])
                    or not isinstance(claims["sub"], str) or not claims["sub"] or _uuid(claims["tid"]) != self.tenant_id
                    or claims["ver"] != "2.0" or claims.get("idtyp") == "app"
                    or not isinstance(claims["nonce"], str) or not _PROOF.fullmatch(claims["nonce"])
                    or not secrets.compare_digest(claims["nonce"], nonce)):
                raise IdentityRejected("Invalid identity token.")
            return _uuid(claims["oid"]), claims["exp"]
        except (jwt.InvalidTokenError, ValueError, TypeError):
            raise IdentityRejected("Invalid identity token.") from None

    def _issue(self, object_id: str, identity_expires: int) -> BrokerSession:
        if self._approved_objects is not None and object_id not in self._approved_objects:
            raise IdentityRejected("Principal is unavailable for federated sign-in.")
        token = secrets.token_urlsafe(32)
        with self.catalog.transaction(write=True) as db:
            now = time.time()
            expires = min(now + _SESSION_TTL, identity_expires)
            entry = db.execute(
                "SELECT subject FROM entra_subjects WHERE tenant_id=? AND object_id=?",
                (self.tenant_id, object_id),
            ).fetchone()
            if not entry or not self._allowed_subject(db, entry["subject"]) or expires <= now:
                raise IdentityRejected("Principal is unavailable for federated sign-in.")
            subject = entry["subject"]
            db.execute("INSERT INTO sessions VALUES(?,?,?,?,NULL)", (_digest(token), subject, now, expires))
            self.catalog.audit(db, "identity-broker", "operator", uuid4().hex, "entra-sign-in", reason=subject)
        return BrokerSession(token, expires)
