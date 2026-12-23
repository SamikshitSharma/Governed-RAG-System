"""Principal lifecycle: credential rotation is separate from role, eligibility and activation changes;
a disabled principal stays disabled until an explicit, authorized and audited reinstatement; a
rejected or undelivered operation leaves neither identity changes nor a usable handoff behind;
publication never replaces or deletes a file the attempt does not own; operational restore is disabled;
and backups, recovered copies and copies of release state can never be served, issue credentials or seed
an operational instance, so a backup-only recovery is a permanent quarantine.
All subjects, roles, authorization references and catalogs here are disposable synthetic fixtures."""
from contextlib import ExitStack, closing, nullcontext
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import enterprise.catalog as catalog_module
from enterprise.catalog import Catalog, Source, hand_off, publish_handoff
import secure_release.state as state


AUTHORIZATION = "OWNER-APPROVAL-FIXTURE-001"
RATIONALE = "Synthetic owner-approved recovery fixture"


def digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class CatalogFixture(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.directory = Path(stack.enter_context(TemporaryDirectory()))
        self.database = self.directory / "catalog-v1.sqlite"
        self.catalog = Catalog(self.database)
        self.catalog.initialize()

    def snapshot(self):
        with self.catalog.transaction() as db:
            return {table: [tuple(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY 1")]
                    for table in ("principals", "research_principals", "recovery_holds", "sessions", "mutations")}

    def principal_audit(self):
        with self.catalog.transaction() as db:
            return [tuple(row) for row in db.execute(
                "SELECT action,previous_authority,resulting_authority,reason FROM mutations "
                "WHERE action LIKE '%-principal%' ORDER BY seq")]

    def holds(self):
        with self.catalog.transaction() as db:
            return [tuple(row) for row in db.execute("SELECT subject,origin FROM recovery_holds ORDER BY 1")]

    def identity(self, token):
        actor = self.catalog.authenticate(digest(token))
        return actor and (actor.subject, actor.role, actor.research)


class RotationSemantics(CatalogFixture):
    def test_first_issuance_provisions_the_stated_role_and_eligibility(self):
        token = self.catalog.rotate("op08-fixture-manager", "manager", research=True)
        self.assertEqual(self.identity(token), ("op08-fixture-manager", "manager", True))
        self.assertEqual(self.principal_audit(),
                         [("provision-principal", None, None, "op08-fixture-manager none -> manager/enabled")])

    def test_rotation_issues_a_new_credential_and_revokes_the_previous_session_only(self):
        first = self.catalog.rotate("op08-fixture-public", "public")
        second = self.catalog.rotate("op08-fixture-public", "public")
        self.assertIsNone(self.identity(first))
        self.assertEqual(self.identity(second), ("op08-fixture-public", "public", False))
        self.assertEqual(self.principal_audit()[-1],
                         ("rotate-principal", None, None, "op08-fixture-public public/enabled -> public/enabled"))

    def test_rotation_cannot_reassign_a_role_in_either_direction(self):
        public = self.catalog.rotate("op08-fixture-public", "public")
        admin = self.catalog.rotate("op08-fixture-admin", "admin")
        before = self.snapshot()
        for subject, role in (("op08-fixture-public", "admin"), ("op08-fixture-admin", "public")):
            with self.subTest(subject=subject, role=role), \
                    self.assertRaisesRegex(ValueError, "cannot change a principal's role"):
                self.catalog.rotate(subject, role)
        self.assertEqual(self.snapshot(), before, "A rejected rotation partially mutated the catalog.")
        self.assertEqual(self.identity(public), ("op08-fixture-public", "public", False))
        self.assertEqual(self.identity(admin), ("op08-fixture-admin", "admin", False))

    def test_rotation_cannot_grant_or_withdraw_research_eligibility(self):
        research = self.catalog.rotate("op08-fixture-research", "engineering", research=True)
        ordinary = self.catalog.rotate("op08-fixture-engineer", "engineering")
        before = self.snapshot()
        for subject, eligible in (("op08-fixture-research", False), ("op08-fixture-engineer", True)):
            with self.subTest(subject=subject), \
                    self.assertRaisesRegex(ValueError, "cannot change research eligibility"):
                self.catalog.rotate(subject, "engineering", research=eligible)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.identity(research), ("op08-fixture-research", "engineering", True))
        self.assertEqual(self.identity(ordinary), ("op08-fixture-engineer", "engineering", False))

    def test_rotation_cannot_reactivate_a_disabled_principal(self):
        token = self.catalog.rotate("op08-fixture-admin", "admin")
        self.catalog.revoke("op08-fixture-admin")
        before = self.snapshot()
        with self.assertRaises(Catalog.PrincipalDisabled):
            self.catalog.rotate("op08-fixture-admin", "admin")
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.identity(token))

    def test_reinstatement_requires_an_explicit_basis_authorization_and_rationale(self):
        self.catalog.rotate("op08-fixture-admin", "admin")
        self.catalog.revoke("op08-fixture-admin")
        before = self.snapshot()
        for basis, authorization, rationale in (
                ("automatic", AUTHORIZATION, RATIONALE), ("administrative-disable", "", RATIONALE),
                ("administrative-disable", "ok", RATIONALE), ("administrative-disable", "CHG 1", RATIONALE),
                ("administrative-disable", AUTHORIZATION, "short"),
                ("administrative-disable", AUTHORIZATION, "Owner approved\nsecond line"),
                ("administrative-disable", AUTHORIZATION, "x" * 201)):
            with self.subTest(basis=basis, authorization=authorization, rationale=rationale[:20]), \
                    self.assertRaises(ValueError):
                self.catalog.reinstate("op08-fixture-admin", "admin", basis=basis,
                                       authorization=authorization, rationale=rationale)
        with self.assertRaises(TypeError):  # No implicit form: basis, authorization and rationale are required.
            self.catalog.reinstate("op08-fixture-admin", "admin")
        self.assertEqual(self.snapshot(), before)

    def test_reinstatement_restores_only_the_recorded_role_and_records_its_authorization(self):
        old = self.catalog.rotate("op08-fixture-admin", "admin")
        self.catalog.revoke("op08-fixture-admin")
        before = self.snapshot()
        for subject, role, basis, message in (
                ("op08-fixture-admin", "manager", "administrative-disable", "cannot change a principal's role"),
                ("op08-fixture-unknown", "public", "administrative-disable", "existing disabled principal"),
                ("op08-fixture-admin", "admin", "recovery-hold", "basis does not match")):
            with self.subTest(subject=subject, role=role, basis=basis), self.assertRaisesRegex(ValueError, message):
                self.catalog.reinstate(subject, role, basis=basis, authorization=AUTHORIZATION, rationale=RATIONALE)
        self.assertEqual(self.snapshot(), before)
        token = self.catalog.reinstate("op08-fixture-admin", "admin", basis="administrative-disable",
                                       authorization=AUTHORIZATION, rationale=RATIONALE)
        self.assertEqual(self.identity(token), ("op08-fixture-admin", "admin", False))
        self.assertIsNone(self.identity(old), "A credential revoked before reinstatement became valid again.")
        self.assertEqual(self.principal_audit()[-1], (
            "reinstate-principal", None, None,
            "op08-fixture-admin admin/disabled -> admin/enabled basis=administrative-disable "
            f"authorization={AUTHORIZATION} research=not-restored rationale={RATIONALE}"))
        with self.assertRaisesRegex(ValueError, "Only a disabled principal"):
            self.catalog.reinstate("op08-fixture-admin", "admin", basis="administrative-disable",
                                   authorization=AUTHORIZATION, rationale=RATIONALE)
        self.assertEqual(self.identity(token), ("op08-fixture-admin", "admin", False))

    def test_reinstatement_removes_rather_than_restores_research_eligibility(self):
        self.catalog.rotate("op08-fixture-research", "auditor", research=True)
        self.catalog.revoke("op08-fixture-research")
        token = self.catalog.reinstate("op08-fixture-research", "auditor", basis="administrative-disable",
                                       authorization=AUTHORIZATION, rationale=RATIONALE)
        self.assertEqual(self.identity(token), ("op08-fixture-research", "auditor", False))
        self.assertEqual(self.snapshot()["research_principals"], [])


class RecoveryHolds(CatalogFixture):
    """Seeding and restore hold principals; they do not reinstate anyone and keep revocations distinct."""

    def setUp(self):
        super().setUp()
        self.active = self.catalog.rotate("op08-fixture-active", "manager", research=True)
        self.revoked = self.catalog.rotate("op08-fixture-revoked", "admin")
        self.catalog.revoke("op08-fixture-revoked")

    def test_seed_or_restore_holds_enabled_principals_and_keeps_revocations_administrative(self):
        for origin in ("seed", "restore"):
            with self.subTest(origin=origin):
                state.reset_sessions(self.database, origin)
                self.assertEqual(self.holds(), [("op08-fixture-active", "seed")], "Holds keep their first origin.")
                self.assertIsNone(self.identity(self.active))
                self.assertEqual([row[2] for row in self.snapshot()["principals"]], [0, 0])
                self.assertEqual(self.snapshot()["research_principals"], [])
        with self.catalog.transaction() as db:
            self.assertEqual([row[0] for row in db.execute(
                "SELECT reason FROM mutations WHERE action='hold-principals' ORDER BY seq")],
                ["seed: 1 enabled principals held; all sessions revoked",
                 "restore: 0 enabled principals held; all sessions revoked"])
        with self.assertRaisesRegex(ValueError, "Unknown recovery hold origin"):
            state.reset_sessions(self.database, "bootstrap")

    def test_held_and_revoked_principals_stay_disabled_without_explicit_reinstatement(self):
        state.reset_sessions(self.database, "restore")
        before = self.snapshot()
        for subject, role, research, message in (
                ("op08-fixture-active", "manager", False, "held after seeding or restore"),
                ("op08-fixture-revoked", "admin", False, "cannot reactivate a disabled principal")):
            with self.subTest(subject=subject), self.assertRaisesRegex(Catalog.PrincipalDisabled, message):
                self.catalog.rotate(subject, role, research=research)
        self.assertEqual(self.snapshot(), before)

    def test_recovery_cannot_undo_a_revocation_and_a_revocation_ends_a_hold(self):
        state.reset_sessions(self.database, "restore")
        before = self.snapshot()
        for subject, role, basis in (("op08-fixture-revoked", "admin", "recovery-hold"),
                                     ("op08-fixture-active", "manager", "administrative-disable")):
            with self.subTest(subject=subject), self.assertRaisesRegex(ValueError, "basis does not match"):
                self.catalog.reinstate(subject, role, basis=basis, authorization=AUTHORIZATION, rationale=RATIONALE)
        self.assertEqual(self.snapshot(), before)
        self.catalog.revoke("op08-fixture-active")  # An operator's revocation supersedes the temporary hold.
        self.assertEqual(self.holds(), [])
        with self.assertRaisesRegex(ValueError, "basis does not match"):
            self.catalog.reinstate("op08-fixture-active", "manager", basis="recovery-hold",
                                   authorization=AUTHORIZATION, rationale=RATIONALE)

    def test_explicit_recovery_reinstates_one_principal_without_research_or_old_sessions(self):
        state.reset_sessions(self.database, "restore")
        token = self.catalog.reinstate("op08-fixture-active", "manager", basis="recovery-hold",
                                       authorization=AUTHORIZATION, rationale=RATIONALE)
        self.assertEqual(self.identity(token), ("op08-fixture-active", "manager", False))
        self.assertIsNone(self.identity(self.active))
        self.assertEqual(self.holds(), [])
        self.assertEqual(self.snapshot()["principals"],
                         [("op08-fixture-active", "manager", 1), ("op08-fixture-revoked", "admin", 0)])
        self.assertIn("basis=recovery-hold", self.principal_audit()[-1][3])


class ReleaseCredentialHandoff(CatalogFixture):
    """secure_release.state issue: locking and full release-state validation are Linux guest concerns and
    are stubbed here; the catalog, exclusive file creation and cleanup are real."""

    def setUp(self):
        super().setUp()
        self.handoff = self.directory / "handoff"
        self.handoff.mkdir()
        # The seed records that every live release state carries.
        state.reset_sessions(self.database, "seed", state.PUBLISHED[state.CORPUS])
        self.enterContext(patch.object(state, "lock_state", lambda root: nullcontext()))
        self.enterContext(patch.object(state, "validate_state", lambda root, **options: {}))

    def issue(self, subject, role, name="role.token"):
        output = self.handoff / name
        state.issue_role(self.directory, subject, role, output)
        return output

    def test_rejected_subject_leaves_no_file_and_a_valid_retry_succeeds(self):
        output = self.handoff / "admin.token"
        with self.assertRaises(ValueError):
            state.issue_role(self.directory, "op08-pilot/admin", "admin", output)
        self.assertFalse(output.exists())
        self.assertEqual(self.snapshot()["principals"], [])
        state.issue_role(self.directory, "op08-pilot-admin", "admin", output)
        self.assertEqual(self.identity(output.read_text(encoding="ascii")), ("op08-pilot-admin", "admin", False))

    def test_rejection_inside_the_catalog_removes_only_this_attempts_file(self):
        self.issue("op08-pilot-public", "public", "first.token")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "cannot change a principal's role"):
            self.issue("op08-pilot-public", "admin", "elevated.token")
        self.assertFalse((self.handoff / "elevated.token").exists())
        self.assertTrue((self.handoff / "first.token").exists())
        self.assertEqual(self.snapshot(), before)

    def test_an_existing_handoff_is_never_overwritten_or_rotated_behind(self):
        output = self.handoff / "admin.token"
        output.write_text("prior-handoff", encoding="ascii")
        with self.assertRaises(FileExistsError):
            state.issue_role(self.directory, "op08-pilot-admin", "admin", output)
        self.assertEqual(output.read_text(encoding="ascii"), "prior-handoff")
        self.assertEqual(self.snapshot()["principals"], [])

    def test_release_issuance_never_reactivates_held_or_revoked_principals(self):
        self.issue("op08-pilot-manager", "manager", "before.token")
        self.issue("op08-pilot-admin", "admin", "admin.token")
        self.catalog.revoke("op08-pilot-admin")
        state.reset_sessions(self.database, "restore")
        before = self.snapshot()
        for subject, role, name, error in (
                ("op08-pilot-manager", "manager", "after.token", Catalog.PrincipalDisabled),
                ("op08-pilot-manager", "admin", "elevated.token", ValueError),
                ("op08-pilot-admin", "admin", "readmit.token", Catalog.PrincipalDisabled)):
            with self.subTest(subject=subject, role=role), self.assertRaises(error):
                self.issue(subject, role, name)
            self.assertFalse((self.handoff / name).exists())
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.identity((self.handoff / "before.token").read_text(encoding="ascii")))

    def test_explicit_release_reinstatement_is_authorized_audited_and_exclusive(self):
        before_token = self.issue("op08-pilot-manager", "manager", "before.token").read_text(encoding="ascii")
        state.reset_sessions(self.database, "restore")
        output = self.handoff / "manager.token"
        before = self.snapshot()
        for options in ({"basis": "recovery-hold", "authorization": "", "rationale": RATIONALE},
                        {"basis": "administrative-disable", "authorization": AUTHORIZATION, "rationale": RATIONALE}):
            with self.subTest(**options), self.assertRaises(ValueError):
                state.reinstate_role(self.directory, "op08-pilot-manager", "manager", output, **options)
            self.assertFalse(output.exists())
        output.write_text("prior-handoff", encoding="ascii")
        with self.assertRaises(FileExistsError):
            state.reinstate_role(self.directory, "op08-pilot-manager", "manager", output,
                                 basis="recovery-hold", authorization=AUTHORIZATION, rationale=RATIONALE)
        self.assertEqual(output.read_text(encoding="ascii"), "prior-handoff")
        self.assertEqual(self.snapshot(), before)
        output.unlink()
        state.reinstate_role(self.directory, "op08-pilot-manager", "manager", output,
                             basis="recovery-hold", authorization=AUTHORIZATION, rationale=RATIONALE)
        self.assertEqual(self.identity(output.read_text(encoding="ascii")), ("op08-pilot-manager", "manager", False))
        self.assertIsNone(self.identity(before_token))
        self.assertIn(f"authorization={AUTHORIZATION}", self.principal_audit()[-1][3])

    def test_release_revocation_ends_access_and_needs_an_administrative_reinstatement(self):
        token = self.issue("op08-pilot-manager", "manager", "before.token").read_text(encoding="ascii")
        self.issue("op08-pilot-public", "public", "other.token")
        before = self.snapshot()
        for subject in ("op08-pilot-manger", "OP08-PILOT-MANAGER", ""):  # A mistyped name never looks like success.
            with self.subTest(subject), self.assertRaisesRegex(ValueError, "Only an existing principal"):
                state.revoke_role(self.directory, subject)
        self.assertEqual(self.snapshot(), before)
        with patch.object(state.os, "umask"), \
                patch.object(sys, "argv", ["state", "revoke", str(self.directory), "op08-pilot-manager"]):
            state.main()
        self.assertIsNone(self.identity(token))
        self.assertIsNotNone(self.identity((self.handoff / "other.token").read_text(encoding="ascii")))
        self.assertEqual(self.principal_audit()[-1][0], "revoke-principal")
        with self.assertRaises(Catalog.PrincipalDisabled):
            self.issue("op08-pilot-manager", "manager", "again.token")
        with self.assertRaisesRegex(ValueError, "basis does not match"):
            state.reinstate_role(self.directory, "op08-pilot-manager", "manager", self.handoff / "held.token",
                                 basis="recovery-hold", authorization=AUTHORIZATION, rationale=RATIONALE)
        state.reinstate_role(self.directory, "op08-pilot-manager", "manager", self.handoff / "back.token",
                             basis="administrative-disable", authorization=AUTHORIZATION, rationale=RATIONALE)
        self.assertIsNone(self.identity(token))

    def test_release_command_line_requires_the_reinstatement_record(self):
        output = self.handoff / "manager.token"
        self.issue("op08-pilot-manager", "manager", "before.token")
        state.reset_sessions(self.database, "restore")
        base = ["state", "reinstate", str(self.directory), "op08-pilot-manager", "manager", str(output)]
        with patch.object(state.os, "umask"):
            for missing in ("--basis", "--authorization", "--rationale"):
                arguments = {"--basis": "recovery-hold", "--authorization": AUTHORIZATION, "--rationale": RATIONALE}
                del arguments[missing]
                with self.subTest(missing=missing), patch.object(sys, "argv", base + [
                        item for pair in arguments.items() for item in pair]), \
                        patch("sys.stderr"), self.assertRaises(SystemExit):
                    state.main()
                self.assertFalse(output.exists())
            with patch.object(sys, "argv", base + ["--basis", "recovery-hold", "--authorization", AUTHORIZATION,
                                                    "--rationale", RATIONALE]):
                state.main()
        self.assertEqual(self.identity(output.read_text(encoding="ascii")), ("op08-pilot-manager", "manager", False))


class EnterpriseRotateCommand(CatalogFixture):
    """python -m enterprise rotate is routine rotation: it never reinstates and never overwrites."""

    def setUp(self):
        super().setUp()
        import enterprise.__main__ as command

        self.command = command
        self.enterContext(patch("enterprise.catalog.DATABASE", self.database))
        self.enterContext(patch.object(command, "RUNTIME", self.directory))
        self.enterContext(patch.object(command, "DATABASE", self.database))

    def rotate(self, *arguments):
        with patch.object(sys, "argv", ["enterprise", "rotate", *arguments]):
            self.command.main()

    def test_rejections_leave_no_artifact_and_existing_handoffs_survive(self):
        output = self.directory / "admin.token"
        with self.assertRaises(ValueError):
            self.rotate("op08-Admin", "admin", "--output", str(output))
        self.assertFalse(output.exists())
        self.rotate("op08-fixture-admin", "admin", "--output", str(output))
        issued = output.read_text(encoding="ascii")
        self.assertEqual(self.identity(issued), ("op08-fixture-admin", "admin", False))
        with self.assertRaises(FileExistsError):
            self.rotate("op08-fixture-admin", "admin", "--output", str(output))
        self.assertEqual(output.read_text(encoding="ascii"), issued)
        self.assertEqual(self.identity(issued), ("op08-fixture-admin", "admin", False))
        self.catalog.revoke("op08-fixture-admin")
        retry = self.directory / "retry.token"
        with self.assertRaises(Catalog.PrincipalDisabled):
            self.rotate("op08-fixture-admin", "admin", "--output", str(retry))
        self.assertFalse(retry.exists())



def residue(directory):
    return sorted(entry.name for entry in directory.iterdir() if entry.name.startswith(".handoff-"))


class ExclusivePublication(unittest.TestCase):
    """enterprise.catalog.publish_handoff: unique private staging, then a hard link that never replaces."""

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.directory = Path(stack.enter_context(TemporaryDirectory()))
        self.output = self.directory / "role.token"

    def test_publication_is_complete_and_leaves_no_staging(self):
        publish_handoff(self.output, "synthetic-credential")
        self.assertEqual(self.output.read_text(encoding="ascii"), "synthetic-credential")
        self.assertEqual(residue(self.directory), [])
        if os.name != "nt":
            self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)

    def test_an_existing_destination_is_never_replaced_or_removed(self):
        self.output.write_text("prior-handoff", encoding="ascii")
        with self.assertRaises(FileExistsError):
            publish_handoff(self.output, "synthetic-credential")
        self.assertEqual(self.output.read_text(encoding="ascii"), "prior-handoff")
        self.assertEqual(residue(self.directory), [])

    def test_staging_failures_publish_nothing_and_clean_only_their_own_staging(self):
        real_close = os.close

        def close_then_fail(descriptor):
            real_close(descriptor)
            raise OSError("synthetic close failure")

        for name, target, effect in (
                ("write", "write", OSError("synthetic write failure")),
                ("fsync", "fsync", OSError("synthetic fsync failure")),
                ("close", "close", close_then_fail),
                ("hard links unsupported", "link", OSError("synthetic: hard links unsupported")),
                ("link interrupted", "link", KeyboardInterrupt())):
            with self.subTest(name), patch.object(catalog_module.os, target, side_effect=effect), \
                    self.assertRaises((OSError, KeyboardInterrupt)):
                publish_handoff(self.output, "synthetic-credential")
            self.assertFalse(self.output.exists(), name)
            self.assertEqual(residue(self.directory), [], name)

    def test_another_writer_at_the_destination_during_staging_survives(self):
        """Codex F3 interleaving: a second writer takes the destination while this attempt is staging."""
        real_fsync = os.fsync
        for fail in (False, True):
            output = self.directory / f"contended-{fail}.token"

            def other_writer(descriptor):
                with open(output, "x", encoding="ascii") as other:
                    other.write("second-synthetic-writer")
                if fail:
                    raise OSError("synthetic fsync failure")
                real_fsync(descriptor)

            with self.subTest(fail=fail), patch.object(catalog_module.os, "fsync", side_effect=other_writer), \
                    self.assertRaises(OSError):
                publish_handoff(output, "synthetic-credential")
            self.assertEqual(output.read_text(encoding="ascii"), "second-synthetic-writer")
        self.assertEqual(residue(self.directory), [])

    def test_a_replaced_staging_file_is_neither_published_as_valid_nor_deleted(self):
        real_link = os.link
        moved = self.directory / "moved-aside"

        def swap_then_link(source, destination):
            os.replace(source, moved)
            Path(source).write_text("foreign-synthetic-content", encoding="ascii")
            real_link(source, destination)

        with patch.object(catalog_module.os, "link", side_effect=swap_then_link), \
                self.assertRaisesRegex(RuntimeError, "replaced before publication") as raised:
            publish_handoff(self.output, "synthetic-credential")
        self.assertIn("void", " ".join(getattr(raised.exception, "__notes__", [])))
        [staging] = residue(self.directory)
        self.assertEqual((self.directory / staging / "credential").read_text(encoding="ascii"),
                         "foreign-synthetic-content")


class CommitFault(sqlite3.Connection):
    """One-shot synthetic COMMIT failure, either before or after the commit takes effect."""
    mode = None

    def commit(self):
        mode, CommitFault.mode = CommitFault.mode, None
        if mode == "before":
            raise sqlite3.OperationalError("synthetic commit failure")
        if mode == "interrupt":
            raise KeyboardInterrupt()  # The process stops between publication and activation.
        super().commit()
        if mode == "after":
            raise sqlite3.OperationalError("synthetic lost commit acknowledgement")


class CredentialActivation(CatalogFixture):
    """Prepare (uncommitted catalog changes and audit row), publish exclusively, then activate by COMMIT."""

    def setUp(self):
        super().setUp()
        self.handoff = self.directory / "handoff"
        self.handoff.mkdir()
        self.prior = self.catalog.rotate("op08-fixture-active", "manager")
        self.catalog.rotate("op08-fixture-revoked", "admin")
        self.catalog.revoke("op08-fixture-revoked")
        real_connect = sqlite3.connect
        self.enterContext(patch.object(catalog_module.sqlite3, "connect",
                                       lambda *args, **options: real_connect(*args, factory=CommitFault, **options)))
        self.addCleanup(setattr, CommitFault, "mode", None)

    def rotate(self, output, subject="op08-fixture-active", role="manager"):
        hand_off(self.catalog, output, lambda deliver: self.catalog.rotate(subject, role, deliver=deliver))

    def reinstate(self, output, subject="op08-fixture-revoked", role="admin"):
        hand_off(self.catalog, output, lambda deliver: self.catalog.reinstate(
            subject, role, basis="administrative-disable", authorization=AUTHORIZATION, rationale=RATIONALE,
            deliver=deliver))

    def assert_unchanged(self, before):
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.identity(self.prior), ("op08-fixture-active", "manager", False))
        self.assertEqual(residue(self.handoff), [])
        Catalog(self.database).initialize()  # A restart neither completes nor resurrects the failed operation.
        self.assertEqual(self.snapshot(), before)

    def test_failed_delivery_changes_no_identity_state_and_leaves_no_file(self):
        for label, operation in (("rotate", self.rotate), ("reinstate", self.reinstate),
                                 ("provision", lambda output: self.rotate(output, "op08-fixture-new", "public"))):
            for target in ("write", "fsync", "link"):
                output = self.handoff / f"{label}-{target}.token"
                before = self.snapshot()
                with self.subTest(operation=label, target=target), \
                        patch.object(catalog_module.os, target, side_effect=OSError("synthetic io failure")), \
                        self.assertRaises(OSError):
                    operation(output)
                self.assertFalse(output.exists())
                self.assert_unchanged(before)
        self.assertEqual(self.principal_audit()[-1][0], "revoke-principal")

    def test_an_existing_destination_rolls_the_rotation_back(self):
        output = self.handoff / "taken.token"
        output.write_text("second-synthetic-writer", encoding="ascii")
        before = self.snapshot()
        with self.assertRaises(FileExistsError):
            self.rotate(output)
        self.assertEqual(output.read_text(encoding="ascii"), "second-synthetic-writer")
        self.assert_unchanged(before)

    def test_a_failure_after_publication_before_commit_voids_the_published_file(self):
        before = self.snapshot()
        real_publish = publish_handoff

        def publish_then(mode):
            def publish(path, token):
                real_publish(path, token)
                CommitFault.mode = mode  # The next COMMIT is the activation of this credential.
            return publish

        for name, interruption in (("commit failure", "before"), ("directory sync failure", "sync"),
                                   ("process interruption", "interrupt")):
            output = self.handoff / f"{interruption}.token"
            context = ExitStack()
            if interruption == "sync":
                context.enter_context(patch.object(catalog_module, "_sync_directory",
                                                   side_effect=OSError("synthetic directory sync failure")))
            else:
                context.enter_context(patch.object(catalog_module, "publish_handoff",
                                                   side_effect=publish_then(interruption)))
            with self.subTest(name), context, \
                    self.assertRaises((OSError, sqlite3.Error, KeyboardInterrupt)) as raised:
                self.reinstate(output)
            self.assertIn("void", " ".join(getattr(raised.exception, "__notes__", [])))
            self.assertTrue(output.exists(), name)
            self.assertIsNone(self.identity(output.read_text(encoding="ascii")), name)
            output.unlink()  # The operator discards the void file, as the error instructs.
            self.assert_unchanged(before)
        self.assertEqual(self.snapshot()["principals"],
                         [("op08-fixture-active", "manager", 1), ("op08-fixture-revoked", "admin", 0)])

    def test_a_lost_commit_acknowledgement_resolves_to_the_committed_outcome(self):
        output = self.handoff / "acknowledged.token"
        real_publish = publish_handoff

        def publish_then_lose_acknowledgement(path, token):
            real_publish(path, token)
            CommitFault.mode = "after"

        with patch.object(catalog_module, "publish_handoff", side_effect=publish_then_lose_acknowledgement):
            self.rotate(output)
        self.assertIsNone(CommitFault.mode, "The synthetic acknowledgement failure did not fire.")
        self.assertEqual(self.identity(output.read_text(encoding="ascii")), ("op08-fixture-active", "manager", False))
        self.assertIsNone(self.identity(self.prior))
        self.assertEqual(self.principal_audit()[-1][0], "rotate-principal")

    def test_an_audit_failure_rolls_back_before_anything_is_published(self):
        with self.catalog.transaction(write=True) as db:
            db.execute("CREATE TRIGGER synthetic_audit_failure BEFORE INSERT ON mutations "
                       "BEGIN SELECT RAISE(ABORT, 'synthetic audit failure'); END")
        before = self.snapshot()
        for label, operation in (("rotate", self.rotate), ("reinstate", self.reinstate)):
            output = self.handoff / "audited.token"
            with self.subTest(operation=label), self.assertRaises(sqlite3.IntegrityError):
                operation(output)
            self.assertFalse(output.exists())
            self.assert_unchanged(before)

    def test_concurrent_revocation_during_delivery_always_takes_effect(self):
        real_publish = publish_handoff
        for fail in (True, False):
            subject = f"op08-fixture-raced-{int(fail)}"
            prior = self.catalog.rotate(subject, "public")
            output = self.handoff / f"raced-{int(fail)}.token"
            started, results = threading.Event(), []

            def revoke():
                started.set()
                try:
                    Catalog(self.database).revoke(subject)
                    results.append("revoked")
                except Exception as exc:  # pragma: no cover - reported through the assertion below
                    results.append(repr(exc))

            worker = threading.Thread(target=revoke)

            def deliver_while_revocation_waits(path, token):
                worker.start()
                started.wait(5)
                time.sleep(0.3)  # The revocation now waits on the uncommitted rotation's write lock.
                if fail:
                    raise OSError("synthetic delivery failure")
                real_publish(path, token)

            with self.subTest(fail=fail), patch.object(catalog_module, "publish_handoff",
                                                       side_effect=deliver_while_revocation_waits):
                if fail:
                    with self.assertRaises(OSError):
                        self.rotate(output, subject, "public")
                else:
                    self.rotate(output, subject, "public")
            worker.join(10)
            self.assertEqual(results, ["revoked"])
            self.assertEqual(output.exists(), not fail)
            self.assertIsNone(self.identity(prior))
            if not fail:
                self.assertIsNone(self.identity(output.read_text(encoding="ascii")))
            with self.catalog.transaction() as db:
                self.assertEqual(db.execute("SELECT enabled FROM principals WHERE subject=?",
                                            (subject,)).fetchone()[0], 0)
            self.assertEqual(self.principal_audit()[-1][0], "revoke-principal")

    def test_release_and_local_paths_share_the_lifecycle(self):
        """Codex iofollow: a delivery failure on either path keeps the previous credential valid."""
        release = self.handoff / "release.token"
        with patch.object(state, "lock_state", lambda root: nullcontext()), \
                patch.object(state, "validate_state", lambda root, **options: {}), \
                patch.object(state, "seeded", lambda catalog: True), \
                patch.object(catalog_module.os, "write", side_effect=OSError("synthetic write failure")), \
                self.assertRaises(OSError):
            state.issue_role(self.directory, "op08-fixture-active", "manager", release)
        self.assertFalse(release.exists())
        self.assertEqual(self.identity(self.prior), ("op08-fixture-active", "manager", False))
        import enterprise.__main__ as command

        local = self.directory / "local.token"
        with patch("enterprise.catalog.DATABASE", self.database), patch.object(command, "RUNTIME", self.directory), \
                patch.object(command, "DATABASE", self.database), \
                patch.object(sys, "argv", ["enterprise", "rotate", "op08-fixture-active", "manager",
                                           "--output", str(local)]), \
                patch.object(catalog_module.os, "write", side_effect=OSError("synthetic write failure")), \
                self.assertRaises(OSError):
            command.main()
        self.assertFalse(local.exists())
        self.assertEqual(self.identity(self.prior), ("op08-fixture-active", "manager", False))
        self.assertEqual(residue(self.directory), [])


TENANT = "00000000-0000-0000-0000-000000000001"
CLIENT = "00000000-0000-0000-0000-000000000002"
OBJECT = "00000000-0000-0000-0000-000000000003"


class ReleaseStateFixture(unittest.TestCase):
    """A real seeded release state on disposable storage. Only the Linux flock and the research projection
    builder are stubbed, and this small fixture is pinned as the synthetic publication; markers, manifests, ledger
    watermark, integrity and catalog checks are real. test_release_data checks the real publications."""

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(state, "lock_state", lambda root: nullcontext()))
        stack.enter_context(patch.object(state, "load_projection", lambda evidence: {"synthetic": True}))
        source = Catalog(self.root / "source.sqlite")
        source.initialize()
        author = source.rotate("op08-fixture-author", "admin")
        source.rotate("op08-fixture-dormant", "manager")
        self.document(source, source.authenticate(digest(author)), "fixture.txt", b"Delay: 8 days")
        with source.transaction(write=True) as db:
            db.execute("UPDATE catalog_state SET corpus=?", (state.CORPUS,))
        stack.enter_context(patch.dict(state.PUBLISHED, {state.CORPUS: state.published_identity(source.file)}))
        ledger = self.root / "ledger.sqlite"
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute("CREATE TABLE calls(id INTEGER PRIMARY KEY, fixture TEXT)")
            db.execute("INSERT INTO calls VALUES(1,'synthetic watermark')")
        self.live = self.root / "live"
        state.initialize_release(source.file, ledger, self.root, self.live)
        self.catalog = Catalog(self.live / state.CATALOG)

    @staticmethod
    def document(catalog, actor, name, content):
        catalog.mutate(actor, "create", uuid4().hex,
                       source=Source(name, "Synthetic fixture", "public", "fixture", "2026-12-04", None, content))

    @staticmethod
    def rows(file, query):
        with closing(sqlite3.connect(file)) as db:
            return [tuple(row) for row in db.execute(query)]

    def principals(self, root):
        return self.rows(root / state.CATALOG, "SELECT subject,role,enabled FROM principals ORDER BY 1")

    def holds(self, root):
        return dict(self.rows(root / state.CATALOG, "SELECT subject,origin FROM recovery_holds"))

    def documents(self, root):
        return self.rows(root / state.CATALOG, "SELECT v.filename FROM documents d JOIN versions v "
                                               "ON v.id=d.current_version WHERE d.deleted=0 ORDER BY 1")

    def audit(self, root):
        return self.rows(root / state.CATALOG, "SELECT seq,action,reason FROM mutations ORDER BY seq")

    def entra(self, catalog):
        try:
            from enterprise.entra_identity import EntraIdentity
        except ImportError as missing:  # pragma: no cover - the identity dependencies are part of the suite
            self.skipTest(f"Entra identity dependencies unavailable: {missing}")
        return EntraIdentity(catalog, TENANT, CLIENT, "https://127.0.0.1:3030/auth/entra/callback",
                             lambda key_id: None, lambda *args: "")

    def bind(self, catalog):
        self.entra(catalog).bind_principal(OBJECT, "op08-fixture-author")

    def refused_restore(self, backup, current, name):
        target = self.root / f"refused-{name}"
        with self.assertRaises(state.RestoreDisabled):
            state.restore_catalog(backup, current, target)
        self.assertFalse(target.exists())
        self.assertEqual([p for p in self.root.iterdir() if p.name.startswith(f".refused-{name}")], [])

    def reinstated(self, root, subject, role, basis):
        output = self.root / f"{uuid4().hex}.token"
        state.reinstate_role(root, subject, role, output, basis=basis, authorization=AUTHORIZATION,
                             rationale=RATIONALE)
        return output.read_text(encoding="ascii")


class ReleaseRestore(ReleaseStateFixture):
    """Operational restore is disabled: no backup, copy or stale state can become an operational instance."""

    def setUp(self):
        super().setUp()
        catalog = self.catalog
        author = self.reinstated(self.live, "op08-fixture-author", "admin", "recovery-hold")
        self.actor = catalog.authenticate(digest(author))
        self.bind(catalog)
        self.user = catalog.rotate("op08-fixture-user", "manager", research=True)
        catalog.rotate("op08-fixture-retired", "public")
        catalog.revoke("op08-fixture-retired")
        self.older = self.root / "older"
        state.backup_state(self.live, self.older)
        # Administrative decisions and identities made after the older backup.
        catalog.revoke("op08-fixture-user")
        catalog.rotate("op08-fixture-later", "public")
        catalog.revoke("op08-fixture-later")
        self.newer_token = catalog.rotate("op08-fixture-newer", "auditor")
        self.document(catalog, self.actor, "later.txt", b"Window: 3 days")
        # A stale copy of the live directory, taken after the older backup but before the newer one.
        self.between = self.root / "between"
        shutil.copytree(self.live, self.between)
        self.newer = self.root / "newer"
        state.backup_state(self.live, self.newer)
        self.current_principals = self.principals(self.live)

    def test_backups_are_marked_as_copies_and_recorded_by_the_live_state(self):
        for backup in (self.older, self.newer):
            self.assertIn(("record-backup", f"backup catalog sha256 {state.sha256(backup / state.CATALOG)}"),
                          [(action, reason) for _, action, reason in self.audit(self.live)])
            self.assertEqual(self.rows(backup / state.CATALOG, "SELECT count(*) FROM backup_copy"), [(1,)])
            self.assertEqual(state.verified_backup(backup)["instance_id"],
                             state.validate_state(self.live)["instance_id"])
        self.assertFalse(state.not_live(self.live / state.CATALOG))

    def test_operational_restore_is_refused_for_every_input(self):
        """F1a: even a genuine live state is refused, so a stale copy can never be mistaken for one."""
        unmarked = self.root / "unmanifested-copy"
        shutil.copytree(self.newer, unmarked)
        (unmarked / "backup-sha256.json").unlink()
        recovered = self.root / "quarantined"
        state.recover_state(self.older, recovered)
        before = state.sha256(self.live / state.CATALOG)
        for name, backup, current in (("genuine-older", self.older, self.live),
                                      ("genuine-newer", self.newer, self.live),
                                      ("aliased", self.older, self.older),
                                      ("newer-backup-as-current", self.older, self.newer),
                                      ("copied-backup-as-current", self.older, unmarked),
                                      ("stale-live-copy", self.older, self.between),
                                      ("quarantined-recovery", self.older, recovered)):
            with self.subTest(name):
                self.refused_restore(backup, current, name)
        self.assertEqual(state.sha256(self.live / state.CATALOG), before)
        self.assertEqual(self.principals(self.live), self.current_principals)
        target = self.root / "cli-restore"
        with patch.object(state.os, "umask"), patch("sys.stderr"), \
                patch.object(sys, "argv", ["state", "restore", str(self.older), str(self.live), str(target)]), \
                self.assertRaises(SystemExit):
            state.main()
        self.assertFalse(target.exists())
        # The name revoked after the older backup stays retired in the only operational state.
        with self.assertRaisesRegex(ValueError, "cannot change a principal's role"):
            state.issue_role(self.live, "op08-fixture-later", "manager", self.root / "later.token")

    def test_seed_refuses_release_state_backups_and_copies_of_them(self):
        recovered = self.root / "quarantined"
        state.recover_state(self.older, recovered)
        loose = self.root / "loose"
        loose.mkdir()
        shutil.copyfile(self.older / state.CATALOG, loose / "backup-catalog.sqlite")
        shutil.copyfile(recovered / state.CATALOG, loose / "quarantined-catalog.sqlite")
        shutil.copyfile(self.between / state.CATALOG, loose / "stale-live-catalog.sqlite")
        with closing(sqlite3.connect(loose / "quarantined-catalog.sqlite")) as db, db:
            db.execute("DELETE FROM backup_copy")  # The quarantine alone still refuses the seed.
        for name, source in (("live", self.live / state.CATALOG), ("backup", self.older / state.CATALOG),
                             ("recovered", recovered / state.CATALOG), ("stale live", self.between / state.CATALOG),
                             ("copied backup", loose / "backup-catalog.sqlite"),
                             ("copied quarantine", loose / "quarantined-catalog.sqlite"),
                             ("copied stale live", loose / "stale-live-catalog.sqlite")):
            target = self.root / f"seed-{name.replace(' ', '-')}"
            with self.subTest(name), self.assertRaisesRegex(RuntimeError, "Seed from an approved source"):
                state.initialize_release(source, self.live / state.LEDGER, self.root, target)
            self.assertFalse(target.exists())
        # Positive control: the synthetic source still seeds a new operational state.
        fresh = self.root / "fresh"
        state.initialize_release(self.root / "source.sqlite", self.root / "ledger.sqlite", self.root, fresh)
        state.require_operational(fresh)

    def test_backup_copies_can_never_be_served_or_issue_credentials(self):
        state.require_operational(self.live)
        output = self.root / "from-backup.token"
        for name, root in (("older", self.older), ("newer", self.newer)):
            with self.subTest(name):
                with self.assertRaisesRegex(RuntimeError, "can never be served"):
                    state.require_operational(root)
                with self.assertRaisesRegex(RuntimeError, "can never be served"):
                    state.issue_role(root, "op08-fixture-author", "admin", output)
                with self.assertRaisesRegex(RuntimeError, "can never be served"):
                    self.reinstated(root, "op08-fixture-retired", "public", "administrative-disable")
                self.assertFalse(output.exists())
        server = (Path(__file__).resolve().parents[1] / "secure_release" / "server.py").read_text(encoding="utf-8")
        self.assertIn("require_operational(STATE)", server)


class EarlierFormatBackup(ReleaseStateFixture):
    """WP2 blocker: backups written before backup marks existed carry only an on-disk manifest. They stay
    verifiable and recoverable for inspection, and no operational entry point accepts them, with or without it."""

    def setUp(self):
        super().setUp()
        self.token = self.catalog.rotate("op08-fixture-operator", "admin")
        self.earlier = self.root / "earlier-live"
        shutil.copytree(self.live, self.earlier)
        with closing(sqlite3.connect(self.earlier / state.CATALOG)) as db, db:
            db.execute("DELETE FROM mutations WHERE action IN ('hold-principals','record-backup')")
            for table in ("recovery_holds", "recovery_quarantine"):
                db.execute(f"DROP TABLE {table}")
        self.backup = self.root / "earlier-backup"
        self.backup.mkdir()
        for name in (state.CATALOG, state.LEDGER):
            state.snapshot(self.earlier / name, self.backup / name)
        for name in (state.MARKER, state.RESEARCH):
            shutil.copyfile(self.earlier / name, self.backup / name)
        self.manifest({name: state.sha256(self.backup / name)
                       for name in (state.CATALOG, state.LEDGER, state.MARKER, state.RESEARCH)})

    def manifest(self, content):
        (self.backup / state.MANIFEST).write_text(content if isinstance(content, str) else json.dumps(content),
                                                  encoding="utf-8")

    def files(self, root):
        return {entry.name: state.sha256(entry) for entry in root.iterdir() if entry.is_file()}

    def assert_not_operational(self, root):
        before, siblings = self.files(root), sorted(entry.name for entry in self.root.iterdir())
        output, target = self.root / "refused.token", self.root / "refused-copy"
        for name, attempt in (
                ("serve", lambda: state.require_operational(root)),
                ("issue", lambda: state.issue_role(root, "op08-fixture-new", "admin", output)),
                ("rotate", lambda: state.issue_role(root, "op08-fixture-operator", "admin", output)),
                ("reinstate", lambda: state.reinstate_role(
                    root, "op08-fixture-author", "admin", output, basis="administrative-disable",
                    authorization=AUTHORIZATION, rationale=RATIONALE)),
                ("revoke", lambda: state.revoke_role(root, "op08-fixture-operator")),
                ("backup", lambda: state.backup_state(root, target)),
                ("seed", lambda: state.initialize_release(root / state.CATALOG, root / state.LEDGER, self.root,
                                                          target))):
            with self.subTest(name, root=root.name), self.assertRaises(RuntimeError) as refusal:
                attempt()
            self.assertNotIn("op08-", str(refusal.exception))
        self.assertEqual(self.files(root), before)  # Not even an audit row reaches the refused source.
        self.assertEqual(sorted(entry.name for entry in self.root.iterdir()), siblings)

    def test_an_intact_earlier_backup_is_verified_but_never_operational(self):
        self.assertFalse(state.not_live(self.backup / state.CATALOG))  # The catalog alone gives no sign.
        self.assertEqual(state.verified_backup(self.backup)["instance_id"],
                         state.validate_state(self.live)["instance_id"])
        # Why it matters: a credential that was live when the backup was made still works in the raw copy.
        self.assertIsNotNone(Catalog(self.backup / state.CATALOG).authenticate(digest(self.token)))
        self.assert_not_operational(self.backup)
        self.assertTrue(state.verified_backup(self.backup))  # Refusals leave the backup verifiable.

    def test_a_lost_damaged_or_linked_manifest_never_opens_the_gate(self):
        for content in ("", "not json", "[]", "{}", json.dumps({state.CATALOG: "0" * 64})):
            with self.subTest(content):
                self.manifest(content)
                self.assert_not_operational(self.backup)
        (self.backup / state.MANIFEST).unlink()
        (self.backup / state.MANIFEST).mkdir()  # Any entry of that name counts, whatever its type.
        self.assert_not_operational(self.backup)
        (self.backup / state.MANIFEST).rmdir()
        self.assert_not_operational(self.backup)  # The four data files alone, as a guest install copies them.
        self.assert_not_operational(self.earlier)  # Indistinguishable from the above, so refused as well.

    def test_a_backup_by_earlier_tooling_of_a_current_state_is_refused_by_its_manifest(self):
        copy = self.root / "rolled-back-image-backup"
        shutil.copytree(self.live, copy)
        (copy / state.MANIFEST).write_text("{}", encoding="utf-8")
        self.assertTrue(state.seeded(copy / state.CATALOG))
        self.assert_not_operational(copy)
        bootstrap = (Path(__file__).resolve().parents[1] / "infra" / "private-pilot" / "bootstrap-guest.sh")
        script = bootstrap.read_text(encoding="utf-8")
        self.assertLess(script.index("test ! -e pilot-seed/backup-sha256.json"), script.index("mkfs.ext4"))

    def test_inspection_recovery_still_accepts_an_earlier_backup(self):
        before, target = self.files(self.backup), self.root / "inspection"
        state.recover_state(self.backup, target)
        self.assertEqual(self.files(self.backup), before)
        self.assertEqual(self.documents(target), self.documents(self.backup))
        self.assertTrue(all(enabled == 0 for *_, enabled in self.principals(target)))
        self.assertIsNone(Catalog(target / state.CATALOG).authenticate(digest(self.token)))
        self.assert_not_operational(target)

    def test_recovery_refuses_unusable_backups_without_leaving_anything_behind(self):
        pristine = self.root / "pristine"
        shutil.copytree(self.backup, pristine)

        def edit_marker(**changes):
            marker = self.backup / state.MARKER
            marker.write_text(json.dumps({**json.loads(marker.read_text(encoding="utf-8")), **changes}))

        def query(name, statement):
            with closing(sqlite3.connect(self.backup / name)) as db, db:
                db.execute(statement)

        def corrupt():
            data = bytearray((self.backup / state.CATALOG).read_bytes())
            data[4096:8192] = b"\xff" * 4096
            (self.backup / state.CATALOG).write_bytes(data)

        good = {name: state.sha256(self.backup / name)
                for name in (state.CATALOG, state.LEDGER, state.MARKER, state.RESEARCH)}
        for name, damage in (
                ("manifest missing", lambda: (self.backup / state.MANIFEST).unlink()),
                ("manifest malformed", lambda: self.manifest("not json")),
                ("manifest incomplete", lambda: self.manifest({state.CATALOG: good[state.CATALOG]})),
                ("catalog altered", lambda: query(state.CATALOG, "UPDATE principals SET role='admin'")),
                ("catalog corrupt", corrupt),
                ("ledger altered", lambda: query(state.LEDGER, "UPDATE calls SET fixture='altered'")),
                ("projection altered", lambda: (self.backup / state.RESEARCH).write_text("{}")),
                ("marker schema", lambda: edit_marker(schema=2)),
                ("marker profile", lambda: edit_marker(operational_profile="hosted")),
                ("marker identity", lambda: edit_marker(instance_id="f" * 32)),
                ("other corpus", lambda: query(state.CATALOG, "UPDATE catalog_state SET corpus='other'")),
                ("ledger missing", lambda: (self.backup / state.LEDGER).unlink())):
            shutil.rmtree(self.backup)
            shutil.copytree(pristine, self.backup)
            damage()
            before, siblings = self.files(self.backup), sorted(entry.name for entry in self.root.iterdir())
            with self.subTest(name), self.assertRaises(Exception) as refusal:
                state.recover_state(self.backup, self.root / "inspection")
            self.assertNotIn("op08-", str(refusal.exception))
            self.assertEqual(self.files(self.backup), before, name)
            self.assertEqual(sorted(entry.name for entry in self.root.iterdir()), siblings, name)


class ReleaseRecovery(ReleaseStateFixture):
    """Loss of the current state: a backup alone cannot establish later administrative decisions, so a
    backup-only recovery is a permanent quarantine (F1b: nothing can be reconciled, provisioned or reinstated)."""

    def setUp(self):
        super().setUp()
        self.reinstated(self.live, "op08-fixture-author", "admin", "recovery-hold")
        self.bind(self.catalog)
        self.catalog.rotate("op08-fixture-user", "manager", research=True)
        self.backup = self.root / "backup"
        state.backup_state(self.live, self.backup)
        # Decisions after the backup, then the live state is lost.
        self.catalog.revoke("op08-fixture-user")
        self.catalog.rotate("op08-fixture-later", "public")
        self.catalog.revoke("op08-fixture-later")
        self.recovered = self.root / "recovered"
        state.recover_state(self.backup, self.recovered)

    def quarantined(self, root=None):
        return self.rows((root or self.recovered) / state.CATALOG, "SELECT count(*) FROM recovery_quarantine")[0][0]

    def assert_every_credential_path_refused(self, root):
        from enterprise.entra_identity import IdentityRejected

        catalog = Catalog(root / state.CATALOG)
        catalog.initialize()  # A restart neither clears nor weakens the quarantine.
        before = self.principals(root)
        output = self.root / f"{uuid4().hex}.token"
        # Outer gate: the release credential commands refuse a quarantined copy outright.
        for name, attempt in (
                ("omitted later name", lambda: state.issue_role(root, "op08-fixture-later", "manager", output)),
                ("unknown name", lambda: state.issue_role(root, "op08-fixture-unknown", "public", output)),
                ("known name", lambda: state.issue_role(root, "op08-fixture-user", "manager", output)),
                ("administrative basis", lambda: self.reinstated(root, "op08-fixture-user", "manager",
                                                                 "administrative-disable")),
                ("recovery basis", lambda: self.reinstated(root, "op08-fixture-author", "admin",
                                                           "recovery-hold"))):
            with self.subTest(name), self.assertRaisesRegex(RuntimeError, "can never be served"):
                attempt()
            self.assertFalse(output.exists())
        # Inner gate: the catalog itself refuses every credential operation, whatever calls it.
        for name, attempt in (
                ("rotate omitted name", lambda: catalog.rotate("op08-fixture-later", "public")),
                ("rotate unknown name", lambda: catalog.rotate("op08-fixture-unknown", "public")),
                ("reinstate administrative", lambda: catalog.reinstate(
                    "op08-fixture-author", "admin", basis="administrative-disable", authorization=AUTHORIZATION,
                    rationale=RATIONALE)),
                ("reinstate recovery", lambda: catalog.reinstate(
                    "op08-fixture-author", "admin", basis="recovery-hold", authorization=AUTHORIZATION,
                    rationale=RATIONALE))):
            with self.subTest(name), self.assertRaises(Catalog.RecoveryQuarantined):
                attempt()
        entra = self.entra(catalog)
        with self.assertRaisesRegex(IdentityRejected, "unavailable"):
            entra._issue(OBJECT, int(time.time()) + 600)  # The binding from the backup yields no session.
        with self.assertRaisesRegex(IdentityRejected, "unavailable"):
            entra.bind_principal("00000000-0000-0000-0000-000000000009", "op08-fixture-user")
        self.assertEqual(self.principals(root), before)
        self.assertEqual(self.rows(root / state.CATALOG, "SELECT count(*) FROM sessions WHERE revoked IS NULL"),
                         [(0,)])

    def test_recovery_is_a_permanent_quarantine_that_no_credential_path_leaves(self):
        self.assertTrue(all(enabled == 0 for *_, enabled in self.principals(self.recovered)))
        self.assertEqual(self.holds(self.recovered), {})
        self.assertEqual(self.rows(self.recovered / state.CATALOG,
                                   "SELECT count(*) FROM research_principals"), [(0,)])
        self.assertEqual(self.quarantined(), 1)
        self.assertNotIn("op08-fixture-later", [subject for subject, *_ in self.principals(self.recovered)])
        self.assertEqual(self.audit(self.recovered)[-1][1], "quarantine-recovery")
        self.assertFalse(hasattr(state, "reconcile_identities") or hasattr(Catalog, "complete_reconciliation"))
        self.assert_every_credential_path_refused(self.recovered)
        # The quarantine cannot leave through the state commands either: restore is disabled, the server
        # refuses it, backup refuses to copy it, and seed refuses it as a source (ReleaseRestore covers seed).
        self.refused_restore(self.backup, self.recovered, "quarantined")
        with self.assertRaisesRegex(RuntimeError, "can never be served"):
            state.require_operational(self.recovered)
        with self.assertRaisesRegex(RuntimeError, "live release state only"):
            state.backup_state(self.recovered, self.root / "backup-of-quarantine")
        self.assertFalse((self.root / "backup-of-quarantine").exists())
        # Recovering the same backup again yields another quarantine, never a promotable state.
        again = self.root / "recovered-again"
        state.recover_state(self.backup, again)
        self.assertEqual(self.quarantined(again), 1)
        self.assert_every_credential_path_refused(again)

    def test_command_line_has_no_promotion_path(self):
        target = self.root / "cli-recovered"
        with patch.object(state.os, "umask"):
            with patch.object(sys, "argv", ["state", "recover", str(self.backup), str(target)]), \
                    patch("builtins.print"):
                state.main()
            with patch.object(sys, "argv", ["state", "reconcile", str(target), "--authorization", AUTHORIZATION,
                                            "--rationale", RATIONALE]), \
                    patch("sys.stderr"), self.assertRaises(SystemExit):
                state.main()
            with patch.object(sys, "argv", ["state", "issue", str(target), "op08-fixture-later", "manager",
                                            str(self.root / "cli.token")]), \
                    self.assertRaisesRegex(RuntimeError, "can never be served"):
                state.main()
        self.assertEqual(self.quarantined(target), 1)
        self.assertFalse((self.root / "cli.token").exists())


if __name__ == "__main__":
    unittest.main()
