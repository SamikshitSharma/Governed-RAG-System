"""Private browser sign-in backed by the pinned Microsoft Entra tenant."""
from __future__ import annotations

from base64 import urlsafe_b64encode
from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
import sqlite3
from threading import Lock
import time
from urllib.parse import urlencode
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
import httpx
import jwt

from api.auth import ENTRA_ORIGIN, SESSION_COOKIE, Authenticated, require_same_origin, trusted_entra_edge
from enterprise.catalog import Catalog, Rejected
from enterprise.entra_identity import KEY_ID, EntraIdentity, IdentityRejected, _uuid

_AUTHORITY = "https://login.microsoftonline.com"
_ATTEMPT_COOKIE = "__Host-grag-entra-attempt"
_ATTEMPT_TTL = 300
_CALLBACK = ENTRA_ORIGIN + "/auth/entra/callback"
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_COOKIE = {"secure": True, "httponly": True, "path": "/"}
_RESPONSE_LIMIT = 256 * 1024
_KEY_TTL = 3600
_REFRESH_COOLDOWN = 15


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate identity field.")
    return result


def _object(value: bytes) -> dict:
    parsed = json.loads(value, object_pairs_hook=_unique_object)
    if not isinstance(parsed, dict):
        raise ValueError("Invalid identity response.")
    return parsed


class MicrosoftTenant:
    """Bounded transport for one tenant's discovery, JWKS, and code exchange."""

    def __init__(self, tenant: str, client: str, certificate: x509.Certificate,
                 key: RSAPrivateKey, *, transport: httpx.BaseTransport | None = None):
        self.tenant = _uuid(tenant)
        self.client = _uuid(client)
        endpoint = f"{_AUTHORITY}/{self.tenant}/oauth2/v2.0"
        self.issuer = f"{_AUTHORITY}/{self.tenant}/v2.0"
        self.authorize = endpoint + "/authorize"
        self.token = endpoint + "/token"
        self.discovery = self.issuer + "/.well-known/openid-configuration"
        self.allowed_jwks = {
            f"{_AUTHORITY}/{self.tenant}/discovery/v2.0/keys",
            f"{_AUTHORITY}/common/discovery/v2.0/keys",
        }
        now = datetime.now(timezone.utc)
        public_key = certificate.public_key()
        if (not isinstance(key, RSAPrivateKey) or key.key_size < 2048
                or not isinstance(public_key, RSAPublicKey)
                or key.public_key().public_numbers() != public_key.public_numbers()
                or not certificate.not_valid_before_utc <= now < certificate.not_valid_after_utc):
            raise ValueError("Invalid Entra client certificate or key.")
        self._certificate = certificate
        self._key = key
        self._thumbprint = urlsafe_b64encode(certificate.fingerprint(hashes.SHA256())).rstrip(b"=").decode("ascii")
        self._http = httpx.Client(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(5, connect=3),
                                  limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
                                  transport=transport)
        self._lock = Lock()
        self._keys: dict[str, RSAPublicKey] = {}
        self._expires = 0.0
        self._last_refresh = -float("inf")

    def _request(self, endpoint: str, *, data: dict | None = None) -> dict:
        if data is None and endpoint not in {self.discovery, *self.allowed_jwks}:
            raise IdentityRejected("Identity endpoint rejected.")
        if data is not None and endpoint != self.token:
            raise IdentityRejected("Identity endpoint rejected.")
        try:
            deadline = time.monotonic() + 6
            with self._http.stream("GET" if data is None else "POST", endpoint, data=data,
                                   headers={"Accept": "application/json", "Accept-Encoding": "identity"}) as reply:
                if (reply.status_code != 200
                        or reply.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"
                        or reply.headers.get("content-encoding", "identity").lower() != "identity"):
                    raise ValueError
                value = bytearray()
                for chunk in reply.iter_raw(chunk_size=16_384):
                    if len(value) + len(chunk) > _RESPONSE_LIMIT or time.monotonic() > deadline:
                        raise ValueError
                    value.extend(chunk)
                if time.monotonic() > deadline:
                    raise ValueError
            return _object(value)
        except (httpx.HTTPError, ValueError, RecursionError):
            raise IdentityRejected("Identity service unavailable.") from None

    def _load_keys(self) -> dict[str, RSAPublicKey]:
        metadata = self._request(self.discovery)
        store = metadata.get("jwks_uri")
        if (metadata.get("issuer") != self.issuer or metadata.get("token_endpoint") != self.token
                or metadata.get("authorization_endpoint") != self.authorize
                or not isinstance(store, str) or store not in self.allowed_jwks):
            raise IdentityRejected("Identity metadata rejected.")
        jwks = self._request(store).get("keys")
        if not isinstance(jwks, list) or not 1 <= len(jwks) <= 64:
            raise IdentityRejected("Identity keys rejected.")
        keys = {}
        for jwk in jwks:
            if not isinstance(jwk, dict) or jwk.get("kty") != "RSA" or jwk.get("use", "sig") != "sig":
                continue
            if jwk.get("issuer", self.issuer) not in (self.issuer, _AUTHORITY + "/{tenantid}/v2.0"):
                continue
            if jwk.get("alg", "RS256") != "RS256":
                continue
            kid = jwk.get("kid")
            if not isinstance(kid, str) or not KEY_ID.fullmatch(kid) or kid in keys:
                raise IdentityRejected("Identity keys rejected.")
            try:
                key = jwt.algorithms.RSAAlgorithm.from_jwk(jwk)
            except (jwt.PyJWTError, TypeError, ValueError):
                raise IdentityRejected("Identity keys rejected.") from None
            if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
                raise IdentityRejected("Identity keys rejected.")
            keys[kid] = key
        if not keys:
            raise IdentityRejected("Identity keys rejected.")
        return keys

    def signing_key(self, kid: str) -> RSAPublicKey | None:
        with self._lock:
            now = time.monotonic()
            fresh = now < self._expires
            if fresh and kid in self._keys:
                return self._keys[kid]
            if now - self._last_refresh < _REFRESH_COOLDOWN:
                return None
            self._last_refresh = now
            self._keys = self._load_keys()
            self._expires = time.monotonic() + _KEY_TTL
            return self._keys.get(kid)

    def exchange(self, code: str, verifier: str, redirect_uri: str) -> str:
        if redirect_uri != _CALLBACK:
            raise IdentityRejected("Identity callback rejected.")
        now = int(time.time())
        if datetime.now(timezone.utc) >= self._certificate.not_valid_after_utc:
            raise IdentityRejected("Identity certificate expired.")
        assertion = jwt.encode(
            {"aud": self.token, "iss": self.client, "sub": self.client,
             "jti": uuid4().hex, "iat": now, "nbf": now, "exp": now + 120},
            self._key, algorithm="PS256", headers={"x5t#S256": self._thumbprint},
        )
        response = self._request(self.token, data={
            "grant_type": "authorization_code", "client_id": self.client, "code": code,
            "redirect_uri": _CALLBACK, "code_verifier": verifier,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": assertion,
        })
        token = response.get("id_token")
        if not isinstance(token, str):
            raise IdentityRejected("Identity response rejected.")
        return token


def install_routes(app: FastAPI, identity: EntraIdentity, tenant: MicrosoftTenant) -> None:
    app.state.entra_enabled = True

    def require_edge(request: Request) -> None:
        if not trusted_entra_edge(request):
            raise HTTPException(404, "Sign-in endpoint unavailable.", headers=_HEADERS)

    @app.post("/auth/entra/start", include_in_schema=False)
    def start(request: Request):
        require_edge(request)
        require_same_origin(request)
        try:
            attempt = identity.begin()
        except IdentityRejected:
            raise HTTPException(429, "Sign-in capacity reached. Try again later.", headers=_HEADERS) from None
        query = urlencode({
            "client_id": tenant.client, "response_type": "code", "response_mode": "query",
            "redirect_uri": _CALLBACK, "scope": "openid profile", "state": attempt.state,
            "nonce": attempt.nonce, "code_challenge": attempt.code_challenge, "code_challenge_method": "S256",
        })
        response = JSONResponse({"authorize_url": tenant.authorize + "?" + query}, headers=_HEADERS)
        response.set_cookie(_ATTEMPT_COOKIE, attempt.browser_binding, max_age=_ATTEMPT_TTL,
                            samesite="lax", **_COOKIE)
        return response

    @app.get("/auth/entra/callback", include_in_schema=False)
    def callback(request: Request):
        require_edge(request)
        try:
            states, codes = request.query_params.getlist("state"), request.query_params.getlist("code")
            if len(states) != 1 or len(codes) != 1 or "error" in request.query_params:
                raise IdentityRejected("Invalid sign-in callback.")
            session = identity.complete_session(
                state=states[0], code=codes[0], browser_binding=request.cookies.get(_ATTEMPT_COOKIE, ""),
            )
        except (IdentityRejected, sqlite3.Error, OSError):
            response = RedirectResponse("/?signin=failed", status_code=303, headers=_HEADERS)
        else:
            response = RedirectResponse("/?signin=complete", status_code=303, headers=_HEADERS)
            response.set_cookie(SESSION_COOKIE, session.value, max_age=max(0, math.floor(session.expires - time.time())),
                                samesite="strict", **_COOKIE)
        response.delete_cookie(_ATTEMPT_COOKIE, samesite="lax", **_COOKIE)
        return response

    @app.post("/auth/entra/signout", include_in_schema=False)
    def signout(request: Request, actor: Authenticated):
        require_edge(request)
        if not getattr(request.state, "entra_cookie", False):
            raise HTTPException(401, "Browser session required.", headers=_HEADERS)
        try:
            identity.catalog.revoke(actor.subject, digest=actor.session_digest, request_id=request.state.request_id)
        except Rejected as denied:
            raise HTTPException(denied.status, "Browser session unavailable.", headers=_HEADERS) from None
        response = Response(status_code=204, headers=_HEADERS)
        response.delete_cookie(SESSION_COOKIE, samesite="strict", **_COOKIE)
        return response


def configure_entra(app: FastAPI, directory: Path) -> None:
    """Load reviewed runtime identity material. No external request runs at startup."""
    try:
        config = _object((directory / "config.json").read_bytes())
        if set(config) != {"tenant_id", "client_id", "bindings"}:
            raise ValueError
        bindings = config["bindings"]
        if (not isinstance(bindings, dict) or len(bindings) > 16
                or not all(isinstance(subject, str) for subject in bindings.values())):
            raise ValueError
        approved = frozenset(_uuid(value) for value in bindings)
        if len(approved) != len(bindings):
            raise ValueError
        certificate = x509.load_pem_x509_certificate((directory / "client-cert.pem").read_bytes())
        key = serialization.load_pem_private_key((directory / "client-key.pem").read_bytes(), password=None)
        tenant = MicrosoftTenant(config["tenant_id"], config["client_id"], certificate, key)
        catalog = Catalog()
        identity = EntraIdentity(catalog, tenant.tenant, tenant.client, _CALLBACK, tenant.signing_key, tenant.exchange,
                                 approved_objects=approved)
        disabled = identity.bind_principals(bindings, skip_disabled=True)
        install_routes(app, identity, tenant)
    except (OSError, ValueError, TypeError, RecursionError, sqlite3.Error):
        raise RuntimeError("Entra configuration unavailable. Check the approved private mount and catalog bindings.") from None
    if disabled or not bindings:
        logging.getLogger(__name__).warning(
            "Entra sign-in: %d of %d listed accounts are disabled and stay blocked.", disabled, len(bindings))
