import hashlib
import json
from base64 import urlsafe_b64encode
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
import time
from tempfile import TemporaryDirectory
from unittest import SkipTest, TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import httpx

try:
    import jwt
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
except ModuleNotFoundError as error:
    if error.name not in {"jwt", "cryptography"}:
        raise
    raise SkipTest("Install the optional requirements-identity.lock for Entra fixtures.") from None

from api.auth import ENTRA_ORIGIN, SESSION_COOKIE, Authenticated
from enterprise.catalog import Catalog
from enterprise.entra_identity import EntraIdentity, IdentityRejected
from enterprise.entra_web import MicrosoftTenant, configure_entra, install_routes


TENANT = str(UUID(int=1))
CLIENT = str(UUID(int=2))
OBJECT = str(UUID(int=3))
CALLBACK = ENTRA_ORIGIN + "/auth/entra/callback"
SUBJECT = "op08-tenant-test"
EDGE = {"X-Governed-TLS": "https"}
CSRF = {"Origin": ENTRA_ORIGIN, "X-Governed-CSRF": "same-origin", "Sec-Fetch-Site": "same-origin"}


class EntraWebTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.next_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "Local fixture")])
        now = datetime.now(timezone.utc)
        cls.cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                    .public_key(cls.client_key.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
                    .sign(cls.client_key, hashes.SHA256()))

    def setUp(self):
        self.calls = []
        self.nonce = ""
        self.challenge = ""
        self.oid = OBJECT
        self.key, self.kid = self.signing_key, "fixture"
        self.metadata_override = {}
        self.jwks_override = None
        self.token_redirect = False
        self.tenant = MicrosoftTenant(TENANT, CLIENT, self.cert, self.client_key,
                                      transport=httpx.MockTransport(self.mock_sign_in))
        self.addCleanup(self.tenant._http.close)
        self.jwks = f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
        stack = ExitStack()
        self.addCleanup(stack.close)
        database = Path(stack.enter_context(TemporaryDirectory())) / "catalog.sqlite"
        catalog = self.catalog = Catalog(database)
        catalog.initialize()
        self.local_token = catalog.rotate(SUBJECT, "public")
        stack.enter_context(patch("enterprise.catalog.DATABASE", database))
        stack.enter_context(patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}))
        self.identity = EntraIdentity(catalog, TENANT, CLIENT, CALLBACK, self.tenant.signing_key, self.tenant.exchange)
        self.identity.bind_principal(OBJECT, SUBJECT)
        self.client = stack.enter_context(TestClient(self.build_app(), base_url=ENTRA_ORIGIN, headers=EDGE))
        self.stack = stack

    def build_app(self, install=None):
        app = FastAPI()

        @app.middleware("http")
        async def request_id(request: Request, call_next):
            request.state.request_id = "fixture"
            return await call_next(request)

        @app.get("/session")
        def session(request: Request, principal: Authenticated):
            return {"role": principal.role, "tag": principal.session_digest[:24]
                    if getattr(request.state, "entra_cookie", False) else None}

        @app.get("/protected")
        @app.post("/protected")
        def protected(principal: Authenticated):
            return {"subject": principal.subject}

        if install is None:
            install_routes(app, self.identity, self.tenant)
        else:
            install(app)
        return app

    def mock_sign_in(self, request):
        url = str(request.url)
        self.calls.append((request.method, url))
        self.assertEqual(request.url.host, "login.microsoftonline.com")
        self.assertEqual(request.url.scheme, "https")
        if url == self.tenant.discovery:
            value = {"issuer": self.tenant.issuer, "authorization_endpoint": self.tenant.authorize,
                     "token_endpoint": self.tenant.token, "jwks_uri": self.jwks, **self.metadata_override}
        elif url == self.jwks:
            entry = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            entry["kid"] = self.kid
            value = {"keys": self.jwks_override if self.jwks_override is not None else [entry]}
        else:
            self.assertEqual(url, self.tenant.token)
            if self.token_redirect:
                return httpx.Response(307, headers={"Location": "https://other.example.invalid/token"})
            form = parse_qs(request.content.decode("ascii"))
            self.assertEqual(form["code"], ["fixture-code"])
            self.assertEqual(form["client_id"], [CLIENT])
            self.assertEqual(form["redirect_uri"], [CALLBACK])
            self.assertEqual(form["grant_type"], ["authorization_code"])
            self.assertEqual(form["client_assertion_type"], ["urn:ietf:params:oauth:client-assertion-type:jwt-bearer"])
            self.assertNotIn("client_secret", form)
            result = urlsafe_b64encode(hashlib.sha256(form["code_verifier"][0].encode("ascii")).digest())
            self.assertEqual(result.rstrip(b"=").decode("ascii"), self.challenge)
            assertion = form["client_assertion"][0]
            cert_hash = urlsafe_b64encode(self.cert.fingerprint(hashes.SHA256())).rstrip(b"=").decode("ascii")
            self.assertEqual(jwt.get_unverified_header(assertion)["x5t#S256"], cert_hash)
            claims = jwt.decode(assertion, self.client_key.public_key(), algorithms=["PS256"], audience=self.tenant.token)
            self.assertEqual((claims["sub"], claims["iss"], claims["exp"] - claims["iat"]), (CLIENT, CLIENT, 120))
            now = int(time.time())
            signed = jwt.encode({"iss": self.tenant.issuer, "aud": CLIENT, "tid": TENANT, "oid": self.oid,
                                 "sub": "fixture", "ver": "2.0", "iat": now, "nbf": now, "exp": now + 60,
                                 "nonce": self.nonce, "roles": ["admin"]},
                                self.key, algorithm="RS256", headers={"kid": self.kid})
            value = {"id_token": signed, "access_token": "fixture-provider-token"}
        return httpx.Response(200, headers={"Content-Type": "application/json"},
                              stream=httpx.ByteStream(json.dumps(value).encode("ascii")))

    def start(self):
        response = self.client.post("/auth/entra/start", headers=CSRF)
        self.assertEqual(response.status_code, 200)
        attempt_cookie = response.headers["set-cookie"]
        for expected in ["__Host-grag-entra-attempt", "HttpOnly", "Secure", "SameSite=lax", "Max-Age=300", "Path=/"]:
            self.assertIn(expected.lower(), attempt_cookie.lower())
        destination = urlsplit(response.json()["authorize_url"])
        self.assertEqual(f"{destination.scheme}://{destination.netloc}{destination.path}", self.tenant.authorize)
        query = parse_qs(destination.query)
        self.assertEqual(query["scope"], ["openid profile"])
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.nonce = query["nonce"][0]
        self.challenge = query["code_challenge"][0]
        return query["state"][0]

    def complete(self, state):
        return self.client.get("/auth/entra/callback", params={"state": state, "code": "fixture-code"},
                               follow_redirects=False)

    def test_browser_callback_to_catalog_cookie_and_revocation(self):
        response = self.complete(self.start())
        self.assertEqual((response.status_code, response.headers["location"]), (303, "/?signin=complete"))
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        session_cookie = response.headers.get_list("set-cookie")[0]
        for expected in [SESSION_COOKIE, "HttpOnly", "Secure", "SameSite=strict", "Path=/"]:
            self.assertIn(expected.lower(), session_cookie.lower())
        self.assertNotIn("fixture-provider-token", str(response.headers))
        identity = self.client.get("/session").json()
        self.assertEqual(identity["role"], "public")
        headers = {"X-Governed-Session": identity["tag"]}
        self.assertEqual(self.client.get("/protected").status_code, 401)
        self.assertEqual(self.client.get("/protected", headers=headers).status_code, 200)
        self.assertEqual(self.client.post("/protected", headers=headers).status_code, 403)
        self.assertEqual(self.client.post("/protected", headers={**headers, **CSRF}).status_code, 200)
        self.assertEqual(self.client.post("/auth/entra/signout", headers={**CSRF, "X-Governed-Session": "old"}).status_code, 401)
        session = self.client.cookies.get(SESSION_COOKIE)
        signed_out = self.client.post("/auth/entra/signout", headers={**headers, **CSRF})
        self.assertEqual(signed_out.status_code, 204)
        self.assertIn("Max-Age=0", signed_out.headers["set-cookie"])
        self.assertEqual(self.client.get("/session", headers={"Authorization": "Bearer " + session}).status_code, 401)
        self.assertEqual(self.client.get("/session", headers={"Authorization": "Bearer " + self.local_token}).status_code, 200)
        with self.catalog.transaction() as db:
            actions = [row["action"] for row in db.execute("SELECT action FROM mutations ORDER BY seq")]
        self.assertEqual(actions[-2:], ["entra-sign-in", "sign-out"])

    def test_callback_replay_and_browser_origin_rejected(self):
        self.assertEqual(self.client.post("/auth/entra/start").status_code, 403)
        self.assertEqual(self.client.post("/auth/entra/start", headers={**CSRF, "X-Governed-TLS": "http"}).status_code, 404)
        self.assertEqual(self.client.post("/auth/entra/start", headers={**CSRF, "Origin": "https://other.example.invalid"}).status_code, 403)
        state = self.start()
        self.assertEqual(self.complete(state).headers["location"], "/?signin=complete")
        self.assertEqual(self.complete(state).headers["location"], "/?signin=failed")
        self.assertEqual(sum(method == "POST" for method, _ in self.calls), 1)

    def test_exchange_redirect_and_unpinned_metadata_rejected(self):
        self.token_redirect = True
        self.assertEqual(self.complete(self.start()).headers["location"], "/?signin=failed")
        self.assertEqual(self.calls, [("POST", self.tenant.token)])
        self.metadata_override["jwks_uri"] = "https://unapproved.example.invalid/keys"
        with self.assertRaises(IdentityRejected):
            self.tenant.signing_key("fixture")
        self.assertEqual(self.calls[-1], ("GET", self.tenant.discovery))

    def test_jwks_reuse_then_rotation_and_expired_cache_fails_closed(self):
        first = self.tenant.signing_key("fixture")
        self.assertEqual(first.public_numbers(), self.signing_key.public_key().public_numbers())
        self.assertIs(first, self.tenant.signing_key("fixture"))
        self.assertEqual(len(self.calls), 2)
        self.key, self.kid = self.next_key, "rotated"
        with patch("enterprise.entra_web.time.monotonic", return_value=self.tenant._last_refresh + 16):
            current = self.tenant.signing_key("rotated")
        self.assertEqual(current.public_numbers(), self.next_key.public_key().public_numbers())
        self.jwks_override = []
        with patch("enterprise.entra_web.time.monotonic", return_value=self.tenant._expires + 1):
            with self.assertRaises(IdentityRejected):
                self.tenant.signing_key("rotated")

    def restart(self, bindings):
        """Start the API again as the release does: from the mounted files, on the same catalog."""
        directory = Path(self.stack.enter_context(TemporaryDirectory()))
        (directory / "config.json").write_text(
            json.dumps({"tenant_id": TENANT, "client_id": CLIENT, "bindings": bindings}), encoding="utf-8")
        (directory / "client-cert.pem").write_bytes(self.cert.public_bytes(serialization.Encoding.PEM))
        (directory / "client-key.pem").write_bytes(self.client_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        with patch("enterprise.entra_web.MicrosoftTenant", return_value=self.tenant):
            app = self.build_app(lambda target: configure_entra(target, directory))
        self.client = self.stack.enter_context(TestClient(app, base_url=ENTRA_ORIGIN, headers=EDGE))

    def signed_in(self):
        self.client.cookies.clear()
        return self.complete(self.start()).headers["location"] == "/?signin=complete"

    def test_restart_after_a_revoked_account_starts_and_keeps_only_that_account_out(self):
        other, subject = str(UUID(int=4)), "op08-tenant-second"
        self.catalog.rotate(subject, "manager")
        both = {OBJECT: SUBJECT, other: subject}
        self.restart(both)
        self.assertTrue(self.signed_in())
        old_session = {"Authorization": "Bearer " + self.client.cookies.get(SESSION_COOKIE)}
        self.catalog.revoke(SUBJECT)
        for name, bindings in (("still listed", both), ("taken off the list", {other: subject})):
            with self.subTest(name):
                if name == "still listed":
                    with self.assertLogs("enterprise.entra_web", "WARNING") as logs:
                        self.restart(bindings)
                    self.assertNotRegex(" ".join(logs.output), f"{OBJECT}|{SUBJECT}|{TENANT}")
                else:
                    self.restart(bindings)
                self.oid = OBJECT
                self.assertFalse(self.signed_in())
                self.assertEqual(self.client.get("/session", headers=old_session).status_code, 401)
                self.oid = other
                self.assertTrue(self.signed_in(), "An account that is still approved must keep working.")
        # Reinstatement opens the catalog account again, but not the sign-in of an account that is off the list.
        self.catalog.reinstate(SUBJECT, "public", basis="administrative-disable",
                               authorization="OWNER-APPROVAL-FIXTURE-001", rationale="Synthetic owner-approved fixture")
        self.oid = OBJECT
        self.assertFalse(self.signed_in())
        self.restart(both)
        self.assertTrue(self.signed_in())

    def test_restart_with_the_only_account_revoked_or_removed_admits_nobody(self):
        self.catalog.revoke(SUBJECT)
        for bindings in ({OBJECT: SUBJECT}, {}):
            with self.subTest(bindings=len(bindings)):
                with self.assertLogs("enterprise.entra_web", "WARNING"):
                    self.restart(bindings)
                self.assertFalse(self.signed_in())
                with self.catalog.transaction() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM mutations WHERE action='entra-sign-in'").fetchone()[0], 0)

    def test_restart_still_refuses_a_list_that_is_wrong(self):
        other, subject, research = str(UUID(int=4)), "op08-tenant-second", "op08-tenant-research"
        self.catalog.rotate(subject, "manager")
        self.catalog.rotate(research, "manager")
        with self.catalog.transaction(write=True) as db:
            db.execute("INSERT INTO research_principals VALUES(?)", (research,))
            before = [tuple(row) for row in db.execute("SELECT * FROM entra_subjects")]
        self.catalog.revoke(research)
        wrong = {"unknown account": {other: "op08-tenant-unknown"}, "disabled research account": {other: research},
                 "malformed identifier": {"not-an-identifier": subject}, "same account twice": {OBJECT: SUBJECT, other: SUBJECT},
                 "too many": {str(UUID(int=100 + n)): subject for n in range(17)}, "not a list of accounts": [OBJECT]}
        for disabled in (False, True):
            if disabled:
                # A disabled account must not hide a conflict: this identity would otherwise sign in as its earlier account.
                self.catalog.revoke(subject)
            for name, bindings in {**wrong, "identity bound to another account": {OBJECT: subject}}.items():
                with self.subTest(name=name, disabled=disabled), self.assertRaisesRegex(RuntimeError, "Entra configuration unavailable"):
                    self.restart(bindings)
            self.catalog.revoke(SUBJECT) if disabled else None
        with self.assertRaisesRegex(RuntimeError, "Entra configuration unavailable"):
            self.restart({other: SUBJECT})  # The disabled account is already bound to another identity.
        with self.catalog.transaction() as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM entra_subjects")], before)
