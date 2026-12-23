from base64 import urlsafe_b64encode
from contextlib import ExitStack, contextmanager
import hashlib
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
import time
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch
from uuid import UUID

try:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
except ModuleNotFoundError as error:
    if error.name not in {"jwt", "cryptography"}:
        raise
    raise SkipTest("Install the optional requirements-identity.lock for Entra fixtures.") from None

from fastapi.testclient import TestClient

from api.main import app
import secure_release.state as state
from enterprise.catalog import Catalog, hash_bytes
from enterprise.entra_identity import EntraIdentity, IdentityRejected


TENANT = str(UUID(int=1))
CLIENT = str(UUID(int=2))
USER = str(UUID(int=3))
OTHER = str(UUID(int=4))
CALLBACK = "https://127.0.0.1:3030/auth/entra/callback"
SUBJECT = "op08-tenant-test"


def headers(token):
    return {"Authorization": "Bearer " + token}


class EntraTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.database = Path(stack.enter_context(TemporaryDirectory())) / "catalog.sqlite"
        self.catalog = Catalog(self.database)
        self.catalog.initialize()
        self.local_token = self.catalog.rotate(SUBJECT, "public")
        self.exchange = Mock()
        self.identity = EntraIdentity(
            self.catalog, TENANT, CLIENT, CALLBACK, {"fixture": self.key.public_key()}, self.exchange,
        )
        self.identity.bind_principal(USER, SUBJECT)
        stack.enter_context(patch("enterprise.catalog.DATABASE", self.database))
        stack.enter_context(patch.dict("os.environ", {"GOVERNED_RAG_PROFILE": "operation08"}, clear=False))

    @contextmanager
    def open_client(self):
        with TestClient(app) as client:
            # /system waits for startup's catalog preparation to finish.
            self.assertEqual(client.get("/system", headers=headers(self.local_token)).status_code, 200)
            yield client

    def signed(self, nonce, overrides=None, key=None, key_id="fixture"):
        now = int(time.time())
        claims = {
            "iss": self.identity.issuer, "aud": CLIENT, "sub": "fixture-subject",
            "nbf": now - 1, "iat": now - 1, "exp": now + 1800, "nonce": nonce,
            "tid": TENANT, "oid": USER, "ver": "2.0", "roles": ["admin"],
            "preferred_username": "other@example.invalid",
        }
        claims.update(overrides or {})
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": key_id})

    def finish(self, attempt, binding=None):
        return self.identity.complete(
            state=attempt.state, browser_binding=attempt.browser_binding if binding is None else binding,
            code="fixture-authorization-code",
        )

    def sign_in(self, **signing_options):
        attempt = self.identity.begin()
        self.exchange.return_value = self.signed(attempt.nonce, **signing_options)
        return self.finish(attempt)

    def federated_count(self):
        with self.catalog.transaction() as db:
            return db.execute("SELECT count(*) FROM mutations WHERE action='entra-sign-in'").fetchone()[0]

    def test_verified_claims_map_to_server_role_and_opaque_bearer(self):
        attempt = self.identity.begin()
        signed = self.signed(attempt.nonce)
        self.exchange.return_value = signed
        token = self.finish(attempt)
        code, verifier, redirect = self.exchange.call_args.args
        challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
        self.assertEqual(challenge.decode("ascii"), attempt.code_challenge)
        self.assertEqual((code, redirect), ("fixture-authorization-code", CALLBACK))
        self.assertEqual(len(token), 43)
        with self.open_client() as client:
            response = client.get("/session", headers=headers(token))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"role": "public", "subject": SUBJECT, "can_revoke": True})
            self.assertEqual(client.get("/catalog-audit", headers=headers(token)).status_code, 403)
            self.assertEqual(client.get("/session", headers=headers(signed)).status_code, 401)
            self.assertEqual(client.get("/session", headers=headers(self.local_token)).status_code, 200)
        digest = hash_bytes(token.encode("ascii"))
        with self.catalog.transaction() as db:
            rows = db.execute("SELECT digest, expires-issued FROM sessions WHERE digest=?", (digest,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], 900)
        self.assertEqual(self.federated_count(), 1)

    def test_browser_binding_callback_validation_and_single_use(self):
        attempt = self.identity.begin()
        self.exchange.return_value = self.signed(attempt.nonce)
        with self.assertRaisesRegex(IdentityRejected, "Invalid sign-in callback"):
            self.finish(attempt, secrets.token_urlsafe(32))
        with self.assertRaisesRegex(IdentityRejected, "Invalid sign-in callback"):
            self.identity.complete(state=None, browser_binding=attempt.browser_binding, code="fixture")
        self.exchange.assert_not_called()
        self.finish(attempt)
        with self.assertRaisesRegex(IdentityRejected, "Invalid sign-in callback"):
            self.finish(attempt)
        self.exchange.assert_called_once()
        self.assertEqual(self.federated_count(), 1)

    def test_long_authorization_code_remains_bounded_and_single_use(self):
        attempt = self.identity.begin()
        callback = {"state": attempt.state, "browser_binding": attempt.browser_binding}
        with self.assertRaisesRegex(IdentityRejected, "Invalid sign-in callback"):
            self.identity.complete(code="a" * 8193, **callback)
        self.exchange.assert_not_called()
        self.exchange.return_value = self.signed(attempt.nonce)
        code = "a" * 3072
        self.identity.complete(code=code, **callback)
        self.assertEqual(self.exchange.call_args.args[0], code)
        with self.assertRaisesRegex(IdentityRejected, "Invalid sign-in callback"):
            self.identity.complete(code=code, **callback)
        self.exchange.assert_called_once()
        self.assertEqual(self.federated_count(), 1)

    def test_token_boundaries_with_known_identity_fixtures(self):
        now = int(time.time())
        for claim, value in (
            ("iss", f"https://login.microsoftonline.com/{OTHER}/v2.0"),
            ("tid", OTHER), ("aud", OTHER), ("aud", [CLIENT]), ("nonce", secrets.token_urlsafe(32)),
            ("iat", now + 600), ("nbf", now + 600), ("exp", now - 1),
            ("ver", "1.0"), ("idtyp", "app"), ("sub", ""), ("oid", None),
        ):
            with self.subTest(claim=claim, value_type=type(value).__name__):
                with self.assertRaisesRegex(IdentityRejected, "Invalid identity token"):
                    self.sign_in(overrides={claim: value})
        for signing_options in ({"key": self.other_key}, {"key_id": "unregistered"}):
            with self.assertRaisesRegex(IdentityRejected, "Invalid identity token"):
                self.sign_in(**signing_options)
        self.assertEqual(self.federated_count(), 0)

    def test_unmapped_disabled_and_research_principals_fail_closed(self):
        with self.assertRaisesRegex(IdentityRejected, "Principal is unavailable"):
            self.sign_in(overrides={"oid": OTHER})
        self.catalog.revoke(SUBJECT)
        with self.assertRaisesRegex(IdentityRejected, "Principal is unavailable"):
            self.sign_in()
        with self.catalog.transaction(write=True) as db:
            # Rotation can no longer change eligibility; model a principal made research-eligible out of band.
            db.execute("UPDATE principals SET enabled=1, role='manager' WHERE subject=?", (SUBJECT,))
            db.execute("INSERT INTO research_principals VALUES(?)", (SUBJECT,))
        with self.assertRaisesRegex(IdentityRejected, "Principal is unavailable"):
            self.sign_in()
        self.assertEqual(self.federated_count(), 0)

    def binding_rows(self):
        with self.catalog.transaction() as db:
            return [tuple(row) for row in db.execute("SELECT * FROM entra_subjects ORDER BY 1, 2")]

    def federated_role(self):
        actor = self.catalog.authenticate(hash_bytes(self.sign_in().encode("ascii")))
        return actor.subject, actor.role, actor.research

    def test_rotation_cannot_elevate_or_reactivate_a_bound_principal(self):
        bindings = self.binding_rows()
        approval = {"authorization": "OWNER-APPROVAL-FIXTURE-001", "rationale": "Synthetic owner-approved fixture"}
        with self.assertRaisesRegex(ValueError, "cannot change a principal's role"):
            self.catalog.rotate(SUBJECT, "admin")
        self.assertEqual(self.federated_role(), (SUBJECT, "public", False))
        self.catalog.revoke(SUBJECT)
        with self.assertRaises(Catalog.PrincipalDisabled):
            self.catalog.rotate(SUBJECT, "public")
        for role, basis, message in (("admin", "administrative-disable", "cannot change a principal's role"),
                                     ("public", "recovery-hold", "basis does not match")):
            with self.subTest(role=role, basis=basis), self.assertRaisesRegex(ValueError, message):
                self.catalog.reinstate(SUBJECT, role, basis=basis, **approval)
            with self.assertRaisesRegex(IdentityRejected, "Principal is unavailable"):
                self.sign_in()
        # Only the explicit reinstatement restores access, and only with the recorded role.
        self.catalog.reinstate(SUBJECT, "public", basis="administrative-disable", **approval)
        self.assertEqual(self.federated_role(), (SUBJECT, "public", False))
        # A restore holds the bound principal too; the binding does not bypass the hold.
        state.reset_sessions(self.database, "restore")
        with self.assertRaisesRegex(IdentityRejected, "Principal is unavailable"):
            self.sign_in()
        with self.assertRaises(Catalog.PrincipalDisabled):
            self.catalog.rotate(SUBJECT, "public")
        self.catalog.reinstate(SUBJECT, "public", basis="recovery-hold", **approval)
        self.assertEqual(self.federated_role(), (SUBJECT, "public", False))
        self.assertEqual(self.binding_rows(), bindings, "Identity lifecycle changes altered the external binding.")

    def test_undelivered_reinstatement_and_recovery_quarantine_keep_federated_sign_in_closed(self):
        import enterprise.catalog as catalog_module
        from enterprise.catalog import hand_off

        bindings = self.binding_rows()
        approval = {"authorization": "OWNER-APPROVAL-FIXTURE-001", "rationale": "Synthetic owner-approved fixture"}
        self.catalog.revoke(SUBJECT)
        output = self.database.parent / "reinstated.token"
        for target in ("write", "fsync", "link"):
            with self.subTest(target=target), \
                    patch.object(catalog_module.os, target, side_effect=OSError("synthetic delivery failure")), \
                    self.assertRaises(OSError):
                hand_off(self.catalog, output, lambda deliver: self.catalog.reinstate(
                    SUBJECT, "public", basis="administrative-disable", deliver=deliver, **approval))
            self.assertFalse(output.exists())
            with self.assertRaisesRegex(IdentityRejected, "Principal is unavailable"):
                self.sign_in()
        # Identity state rebuilt from a backup alone is quarantined for good: no credential path, before or
        # after a restart, and the existing binding never yields a federated session.
        with self.catalog.transaction(write=True) as db:
            db.execute("INSERT INTO recovery_quarantine VALUES(1,?,'backup:synthetic')", (time.time(),))
        for restarted in (self.catalog, Catalog(self.database)):
            restarted.initialize()
            for name, attempt in (
                    ("reinstate", lambda: restarted.reinstate(SUBJECT, "public", basis="administrative-disable",
                                                              **approval)),
                    ("rotate", lambda: restarted.rotate(SUBJECT, "public")),
                    ("provision", lambda: restarted.rotate("op08-tenant-unknown", "manager"))):
                with self.subTest(name=name), self.assertRaises(Catalog.RecoveryQuarantined):
                    attempt()
            with self.assertRaisesRegex(IdentityRejected, "Principal is unavailable"):
                self.sign_in()
        self.assertEqual(self.binding_rows(), bindings)

    def test_owner_binding_is_persistent_and_conflicts_do_not_change_it(self):
        other_subject = "op08-tenant-reviewer"
        self.catalog.rotate(other_subject, "auditor")
        restarted = EntraIdentity(
            Catalog(self.database), TENANT, CLIENT, CALLBACK, {"fixture": self.key.public_key()}, self.exchange,
        )
        restarted.bind_principal(USER, SUBJECT)
        with self.assertRaisesRegex(IdentityRejected, "binding already exists"):
            restarted.bind_principal(USER, other_subject)
        with self.assertRaisesRegex(IdentityRejected, "binding already exists"):
            restarted.bind_principal(OTHER, SUBJECT)
        attempt = restarted.begin()
        self.exchange.return_value = self.signed(attempt.nonce)
        token = restarted.complete(state=attempt.state, browser_binding=attempt.browser_binding, code="fixture")
        with self.open_client() as client:
            self.assertEqual(client.get("/session", headers=headers(token)).json()["subject"], SUBJECT)

    def test_expiry_and_sign_out_apply_to_federated_sessions(self):
        expiry = int(time.time()) + 90
        token = self.sign_in(overrides={"exp": expiry})
        with self.catalog.transaction() as db:
            persisted = db.execute("SELECT expires FROM sessions WHERE digest=?",
                                   (hash_bytes(token.encode("ascii")),)).fetchone()[0]
        self.assertEqual(persisted, expiry)
        with self.open_client() as client:
            with patch("enterprise.catalog.time.time", return_value=expiry - 0.1):
                self.assertEqual(client.get("/session", headers=headers(token)).status_code, 200)
            with patch("enterprise.catalog.time.time", return_value=expiry):
                self.assertEqual(client.get("/session", headers=headers(token)).status_code, 401)
            self.assertEqual(client.post("/session-revoke", headers=headers(token)).status_code, 200)
        with self.open_client() as reopened:
            self.assertEqual(reopened.get("/session", headers=headers(token)).status_code, 401)
            self.assertEqual(reopened.get("/session", headers=headers(self.local_token)).status_code, 200)

    def test_pending_expiry_and_exchange_failure_issue_no_session(self):
        with patch("enterprise.entra_identity.time.monotonic", return_value=1):
            attempt = self.identity.begin()
        with patch("enterprise.entra_identity.time.monotonic", return_value=301):
            with self.assertRaisesRegex(IdentityRejected, "Invalid sign-in callback"):
                self.finish(attempt)
        self.exchange.assert_not_called()
        attempt = self.identity.begin()
        self.exchange.side_effect = TimeoutError("supplier detail")
        with self.assertRaisesRegex(IdentityRejected, "^Identity service unavailable\\.$"):
            self.finish(attempt)
        with self.assertRaisesRegex(IdentityRejected, "Invalid sign-in callback"):
            self.finish(attempt)
        self.assertEqual(self.federated_count(), 0)

    def test_audit_failure_rolls_back_issuance_and_consumes_callback(self):
        attempt = self.identity.begin()
        self.exchange.return_value = self.signed(attempt.nonce)
        with patch.object(Catalog, "audit", side_effect=sqlite3.OperationalError("fixture")):
            with self.assertRaises(sqlite3.OperationalError):
                self.finish(attempt)
        with self.catalog.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sessions").fetchone()[0], 1)
        with self.assertRaisesRegex(IdentityRejected, "Invalid sign-in callback"):
            self.finish(attempt)
