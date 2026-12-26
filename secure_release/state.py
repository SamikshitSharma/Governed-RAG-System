"""Build, back up and recover offline-only release state with SQLite snapshots."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import time
from uuid import uuid4

STATE = Path("/state")
CATALOG = "catalog-v1.sqlite"
LEDGER = "provider-ledger.sqlite"
RESEARCH = "research-summary.json"
MARKER = "release-state.json"
MANIFEST = "backup-sha256.json"
CORPUS = "alder-circuit-enterprise-v2.0.0"
# The authentic public corpus is accepted only as its pinned snapshot, whose published catalog carries the documents.
# Same values as enterprise.public_corpus, which is not imported here: it would load config before the server sets it.
PUBLIC_CORPUS = "ukgov-functional-standards-public-v1"
PUBLIC_SNAPSHOT = "fc60218468439e7dc3a000b55c9b85f5f6721be401a866f8aa2eb7fa67111891"
# SHA-256 of the complete published records of each corpus (see published_identity), derived from the frozen source
# snapshots in enterprise/data and never from a catalog being seeded. tests/test_release_data.py derives them again.
PUBLISHED = {
    CORPUS: "1c84971368d810c284b20d31f2fe74aff0045fe526a50b66446b50f0bd0ad80a",
    PUBLIC_CORPUS: "e32a5de246a180aecac813db062d7a598e9ec7f3733d720df48208b6610c08a9",
}
# Written into every backup's own catalog copy, so that a backup (or a copy of one) is recognised and can
# never be served, issue credentials or seed a new release state.
BACKUP_COPY = """CREATE TABLE IF NOT EXISTS backup_copy(
    id INTEGER PRIMARY KEY CHECK(id=1), instance_id TEXT NOT NULL, taken_at REAL NOT NULL
)"""


def file_in(root: Path, name: str) -> Path:
    path = root / name
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Expected existing regular state file {name}.")
    return path


def database(file: Path, mode: str = "ro"):
    return closing(sqlite3.connect(file.absolute().as_uri() + "?mode=" + mode, uri=True, timeout=5))


def sha256(file: Path) -> str:
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def local_mount(root: Path) -> bool:
    # A bind mount can share its containing filesystem's device number.
    exact = str(root.resolve()).replace("\\", "\\134").replace(" ", "\\040")
    with Path("/proc/self/mountinfo").open() as info:
        for line in info:
            before, _, after = line.partition(" - ")
            if (before.split()[4] == exact and after.split()[0] in {"ext4", "xfs"}
                    and "rw" in before.split()[5].split(",")):
                return True
    return False


def release_catalog(catalog: Path) -> tuple[int, str]:
    """The generation and corpus of a populated catalog of an approved release corpus."""
    with database(catalog) as db:
        row = db.execute("SELECT generation,corpus,snapshot_sha FROM catalog_state WHERE id=1").fetchone()
        if row is None or row[0] < 1 or not (row[1] == CORPUS or tuple(row[1:]) == (PUBLIC_CORPUS, PUBLIC_SNAPSHOT)):
            raise RuntimeError("Expected a populated operational catalog of an approved release corpus.")
        if not db.execute("SELECT 1 FROM versions LIMIT 1").fetchone():
            raise RuntimeError("The operational catalog has no known version history.")
        return row[0], row[1]


def catalog_status(root: Path) -> int:
    return release_catalog(file_in(root, CATALOG))[0]


def read_research(root: Path) -> dict | None:
    file = file_in(root, RESEARCH)
    expected = json.loads(file_in(root, MARKER).read_text(encoding="utf-8"))["research_sha256"]
    content = file.read_bytes()
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError("Research projection digest does not match.")
    return json.loads(content)


def ledger_fingerprint(file: Path) -> str:
    with database(file) as db:
        rows = db.execute("SELECT * FROM calls ORDER BY id").fetchall()
    if not rows:
        raise RuntimeError("Expected the cumulative provider ledger.")
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def integrity(file: Path) -> None:
    with database(file) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute(
            "PRAGMA foreign_key_check"
        ).fetchone():
            raise RuntimeError(f"Integrity verification failed for {file.name}.")


def validate_state(root: Path, *, require_mount: bool = False) -> dict:
    if not root.is_dir() or root.is_symlink() or require_mount and not local_mount(root):
        raise RuntimeError("Operational state requires a writable local ext4 or XFS mount.")
    marker = json.loads(file_in(root, MARKER).read_text(encoding="utf-8"))
    if marker["schema"] != 1 or marker["operational_profile"] != "offline-only":
        raise RuntimeError("Unexpected operational state marker.")
    if len(marker["instance_id"]) != 32:
        raise RuntimeError("Invalid release instance identifier.")
    generation = catalog_status(root)
    ledger = file_in(root, LEDGER)
    if ledger_fingerprint(ledger) != marker["ledger_sha256"]:
        raise RuntimeError("Provider ledger does not match the approved accounting watermark.")
    read_research(root)
    for name in (CATALOG, LEDGER):
        integrity(file_in(root, name))
    return {**marker, "generation": generation}


@contextmanager
def lock_state(root: Path):
    import fcntl

    # The marker is stable for the lifetime of a mounted state directory.
    with file_in(root, MARKER).open("rb") as marker:
        fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def snapshot(source: Path, target: Path) -> None:
    if source.is_symlink() or not source.is_file():
        raise RuntimeError("An existing SQLite source is required.")
    with database(source) as live, closing(sqlite3.connect(target)) as backup:
        live.backup(backup)
        backup.execute("PRAGMA journal_mode=DELETE")
    integrity(target)


@contextmanager
def new_directory(target: Path):
    target = target.absolute()
    if target.exists():
        raise FileExistsError(target)
    staging = target.with_name(f".{target.name}.{uuid4().hex}.partial")
    staging.mkdir(mode=0o700)
    try:
        yield staging
        staging.rename(target)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def load_projection(evidence: Path) -> dict:
    from api.research import integration_projection, research_projection

    return {**research_projection(evidence), "integration": integration_projection(evidence)}


def reset_sessions(catalog: Path, origin: str = "seed", publication: str | None = None) -> None:
    """Revoke every session and disable every principal of a seeded or restored catalog.

    With publication, the same transaction records which verified publication the catalog was seeded from, and
    clears decision records copied from the source: a new release starts its own. The source keeps its records.

    Principals that were enabled are recorded as held, so that each one can later be reinstated
    explicitly on the recovery-hold basis. Principals already disabled by an operator are not held
    and keep their administrative disablement. Nothing here re-enables any principal.
    """
    from enterprise.catalog import DECISIONS, RECOVERY_HOLDS

    if origin not in ("seed", "restore"):
        raise ValueError("Unknown recovery hold origin.")
    with database(catalog, "rw") as db, db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        db.execute(RECOVERY_HOLDS)
        held = db.execute("INSERT OR IGNORE INTO recovery_holds SELECT subject,?,? FROM principals WHERE enabled=1",
                          (origin, now)).rowcount
        db.execute("""INSERT INTO mutations(request_id,at,actor,role,action,result,reason)
                      VALUES(?,?,'local-operator','operator','hold-principals','committed',?)""",
                   (uuid4().hex, now, f"{origin}: {held} enabled principals held; all sessions revoked"))
        if publication:
            db.execute("""INSERT INTO mutations(request_id,at,actor,role,action,result,reason)
                          VALUES(?,?,'local-operator','operator','verify-publication','committed',?)""",
                       (uuid4().hex, now, publication))
            db.execute(DECISIONS)
            db.execute("DELETE FROM decisions")
        db.execute("UPDATE sessions SET revoked=COALESCE(revoked,?)", (now,))
        db.execute("UPDATE principals SET enabled=0")
        db.execute("DELETE FROM research_principals")
        db.execute("DELETE FROM rate_windows")


def has_rows(catalog: Path, table: str) -> bool:
    with database(catalog) as db:
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                    and db.execute(f"SELECT 1 FROM {table}").fetchone())


def not_live(catalog: Path) -> bool:
    """Whether a catalog is a backup copy or a quarantined recovery, which can never act as live state."""
    return has_rows(catalog, "backup_copy") or has_rows(catalog, "recovery_quarantine")


# Audit actions written only by the release tooling. A catalog carrying any of them has been release state
# (seeded, backed up, restored by an earlier candidate, or recovered) and is never a seed source.
RELEASE_ACTIONS = ("hold-principals", "verify-publication", "record-backup", "restore-documents", "quarantine-recovery",
                   "require-identity-reconciliation")


def released(catalog: Path) -> bool:
    with database(catalog) as db:
        return bool(db.execute(f"SELECT 1 FROM mutations WHERE action IN ({','.join('?' * len(RELEASE_ACTIONS))})",
                               RELEASE_ACTIONS).fetchone()) or has_rows(catalog, "recovery_holds")


def seeded(catalog: Path) -> bool:
    """Whether this release's seed command created the catalog (see reset_sessions). The audit rows are permanent.

    Earlier tooling held principals without checking the records and the index, so a state it seeded may be
    incomplete. Only a catalog that also records an approved publication, verified while seeding, is accepted.
    """
    with database(catalog) as db:
        verified = db.execute("SELECT reason FROM mutations WHERE action='verify-publication' AND result='committed'")
        return bool(db.execute("""SELECT 1 FROM mutations WHERE action='hold-principals' AND result='committed'
                                  AND reason LIKE 'seed:%'""").fetchone()
                    and {row[0] for row in verified} & set(PUBLISHED.values()))


def require_operational(root: Path) -> None:
    """Accept only a state that is positively live: refuse to serve, back up or issue credentials from any other.

    Backups made by earlier release tooling carry no mark inside their catalog, so the absence of a mark proves
    nothing. A backup manifest beside the files refuses the state whether or not it still verifies, and a catalog
    without this release's seed record is refused because it cannot be told apart from such a backup whose
    manifest was left behind. verified_backup and the quarantined recover_state still accept earlier backups.
    """
    catalog = file_in(root, CATALOG)
    if os.path.lexists(root / MANIFEST) or not_live(catalog):
        raise RuntimeError("This state is a backup or quarantined recovery copy: it can never be served or issue "
                           "credentials.")
    if not seeded(catalog):
        raise RuntimeError("This state has no complete seed record from this release, so it may be a backup made by "
                           "earlier tooling, or an earlier state whose content was never verified: it can never be "
                           "served or issue credentials. Seed a new release state.")


def published_identity(catalog: Path) -> str:
    """SHA-256 of every source record in a catalog, in a canonical form.

    It covers the corpus and index configuration and every column of every document and version: content, checksum,
    source, licence and revision labels, classification, access list and relationships. Only the publication
    timestamps are left out. The generation is checked separately. The one permitted extra is a deleted record that
    an operator added to the synthetic catalog: it has no published version and can never be retrieved.
    """
    from enterprise.catalog import APPROVED_PROVENANCE

    def records(db, query, *values):
        cursor = db.execute(query, values)
        names = [column[0] for column in cursor.description]
        return [{name: {"bytes": value.hex()} if isinstance(value, bytes) else value
                 for name, value in zip(names, row, strict=True)
                 if name not in ("created_at", "modified_at", "generation")} for row in cursor]

    with database(catalog) as db:
        configuration = records(db, "SELECT * FROM catalog_state")
        withdrawn = "SELECT id FROM documents WHERE 0"
        if [row["corpus"] for row in configuration] == [CORPUS]:
            withdrawn = f"""SELECT id FROM documents WHERE deleted=1 AND id NOT IN (
                            SELECT doc_id FROM versions WHERE provenance='{APPROVED_PROVENANCE}')"""
        content = {"catalog": configuration,
                   "documents": records(db, f"SELECT * FROM documents WHERE id NOT IN ({withdrawn}) ORDER BY id"),
                   "versions": records(db, f"SELECT * FROM versions WHERE doc_id NOT IN ({withdrawn}) ORDER BY id")}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verify_publication(catalog: Path) -> str:
    """Accept only the exact approved publication with a complete, matching retrieval index. Return its identity.

    The records must equal the pinned publication. The index is then rebuilt from those records by the function that
    publishes it, and compared chunk by chunk, so a missing, extra, altered or misplaced chunk or vector is refused.
    This applies to a seed source only. Authorized changes after seeding are never compared with the publication.
    """
    from enterprise.catalog import APPROVED_PROVENANCE, local_index

    with database(catalog) as db:
        # Seeding writes to the identity tables after this check, so nothing may react to those writes.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')").fetchone():
            raise RuntimeError("The source catalog contains unexpected database objects.")
        corpus = db.execute("SELECT corpus FROM catalog_state WHERE id=1").fetchone()[0]
    identity = published_identity(catalog)
    if identity != PUBLISHED[corpus]:
        raise RuntimeError("The source catalog does not hold exactly the approved publication: a record, its source "
                           "details or its classification is missing, added or changed. Publish the corpus again.")
    with database(catalog) as db:
        total = 0
        for version, raw, provenance, count in db.execute("SELECT id,content,provenance,chunk_count FROM versions"):
            stored = db.execute("SELECT pos,body,checksum,local_vector,dense_vector FROM chunks WHERE version_id=? "
                                "ORDER BY pos", (version,)).fetchall()
            # Learned vectors exist only for the curated synthetic records. This offline release never reads them.
            if (count != len(stored) or [row[:4] for row in stored] != local_index(raw)
                    or provenance != APPROVED_PROVENANCE and any(row[4] is not None for row in stored)):
                raise RuntimeError("The retrieval index of the source catalog is incomplete or does not match its "
                                   "records. Publish the corpus again.")
            total += len(stored)
        if db.execute("SELECT count(*) FROM chunks").fetchone()[0] != total:
            raise RuntimeError("The retrieval index of the source catalog holds chunks that belong to no record.")
    return identity


def initialize_release(source_catalog: Path, source_ledger: Path, evidence: Path, target: Path) -> dict:
    # Seeding takes an approved source catalog only: never release state, a copy of it, a backup or a
    # recovered copy, which would otherwise let stale identity state re-enter service through recovery holds.
    def refuse_release_state(catalog):
        if not_live(catalog) or released(catalog):
            raise RuntimeError("Seed from an approved source catalog, not from release state or a backup.")

    if any(os.path.lexists(source_catalog.parent / name) for name in (MARKER, MANIFEST)):
        raise RuntimeError("Seed from an approved source catalog, not from release state or a backup.")
    refuse_release_state(source_catalog)
    # The frozen research results describe the synthetic corpus, so a public release never shows them.
    projection = None if release_catalog(source_catalog)[1] == PUBLIC_CORPUS else load_projection(evidence)
    # Call only with an approved source catalog and a quiescent authoritative ledger.
    with new_directory(target) as output:
        before = ledger_fingerprint(source_ledger)
        snapshot(source_catalog, output / CATALOG)
        snapshot(source_ledger, output / LEDGER)
        if ledger_fingerprint(source_ledger) != before or ledger_fingerprint(output / LEDGER) != before:
            raise RuntimeError("The authoritative provider ledger changed during handoff.")
        # Everything below judges this private copy, which is what the release will hold, never the source again.
        refuse_release_state(output / CATALOG)
        generation, corpus = release_catalog(output / CATALOG)
        if (corpus == PUBLIC_CORPUS) != (projection is None):
            raise RuntimeError("The source catalog changed during handoff.")
        if corpus == PUBLIC_CORPUS and generation != 1:
            raise RuntimeError("Seed the public corpus from an unmodified publication: this catalog was changed after "
                               "it was published, so its records and provenance may differ from the snapshot.")
        # Before the seed record exists, which is what makes a state eligible.
        identity = verify_publication(output / CATALOG)
        reset_sessions(output / CATALOG, "seed", identity)
        (output / RESEARCH).write_text(json.dumps(projection, ensure_ascii=False), encoding="utf-8")
        marker = {"schema": 1, "operational_profile": "offline-only", "instance_id": uuid4().hex, "ledger_sha256": before,
                  "research_sha256": sha256(output / RESEARCH)}
        (output / MARKER).write_text(json.dumps(marker), encoding="utf-8")
        return validate_state(output)


def backup_state(source: Path, target: Path) -> dict:
    with lock_state(source), new_directory(target) as output:
        before = validate_state(source)
        try:
            require_operational(source)
        except RuntimeError as refusal:
            raise RuntimeError(f"Back up the live release state only. {refusal}") from None
        for name in (CATALOG, LEDGER):
            snapshot(file_in(source, name), output / name)
        for name in (MARKER, RESEARCH):
            shutil.copyfile(file_in(source, name), output / name)
        with database(output / CATALOG, "rw") as db, db:
            db.execute(BACKUP_COPY)
            db.execute("INSERT INTO backup_copy VALUES(1,?,?)", (before["instance_id"], time.time()))
        integrity(output / CATALOG)
        after = validate_state(output)
        if before != after:
            raise RuntimeError("Release state changed during backup.")
        # The live state's audit records the exact backup it produced.
        with database(file_in(source, CATALOG), "rw") as db, db:
            db.execute("""INSERT INTO mutations(request_id,at,actor,role,action,result,reason)
                          VALUES(?,?,'local-operator','operator','record-backup','committed',?)""",
                       (uuid4().hex, time.time(), f"backup catalog sha256 {sha256(output / CATALOG)}"))
        manifest = {name: sha256(output / name) for name in (CATALOG, LEDGER, MARKER, RESEARCH)}
        (output / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return after


def verified_backup(backup: Path) -> dict:
    marker = validate_state(backup)
    manifest = json.loads(file_in(backup, MANIFEST).read_text(encoding="utf-8"))
    for name in (CATALOG, LEDGER, MARKER, RESEARCH):
        if manifest[name] != sha256(file_in(backup, name)):
            raise RuntimeError("Backup file verification failed.")
    return marker


class RestoreDisabled(RuntimeError):
    """Operational restore is not available in this release."""


RESTORE_DISABLED = (
    "Operational restore is disabled in this release. The authoritative current identity state cannot be "
    "established reliably in this architecture, so no backup is restored into service. Back up as usual; "
    "use 'recover' only for a permanently quarantined copy for inspection.")


def restore_catalog(*_args, **_kwargs) -> dict:
    """Refuse: restoring a backup into an operational state is disabled in this release.

    Restore needs the authoritative current identity state, and a stale copy of the live state cannot be
    told apart from the live state within this local architecture. Rather than accept that, no backup is
    ever restored into an operational instance. backup_state and the quarantined recover_state remain.
    """
    raise RestoreDisabled(RESTORE_DISABLED)


def recover_state(backup: Path, target: Path) -> dict:
    """Rebuild a quarantined copy of release state from a verified backup alone, after the current state is lost.

    A backup cannot show administrative decisions taken after it was made, and nothing in this system can
    establish them, so a recovery is never promoted to service. The copy disables every
    principal without a recovery hold (so the recovery-hold basis can never apply), revokes every session,
    removes research eligibility and is quarantined permanently: no credential can be issued, rotated or
    reinstated in it, by any path. It serves inspection and verification of the backed-up content only.
    Returning to service after losing the current state means a new seed (initialize_release) with
    identities provisioned afresh from the operator's own records. The ledger and marker are the backup's.
    """
    from enterprise.catalog import RECOVERY_HOLDS, RECOVERY_QUARANTINE

    with new_directory(target) as output:
        verified_backup(backup)
        source = sha256(file_in(backup, CATALOG))
        snapshot(file_in(backup, CATALOG), output / CATALOG)
        snapshot(file_in(backup, LEDGER), output / LEDGER)
        for name in (RESEARCH, MARKER):
            shutil.copyfile(file_in(backup, name), output / name)
        with database(output / CATALOG, "rw") as db, db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            db.execute(RECOVERY_HOLDS)
            db.execute(RECOVERY_QUARANTINE)
            db.execute("INSERT OR REPLACE INTO recovery_quarantine VALUES(1,?,?)", (now, f"backup:{source}"))
            disabled = db.execute("SELECT count(*) FROM principals").fetchone()[0]
            db.execute("""INSERT INTO mutations(request_id,at,actor,role,action,result,reason)
                          VALUES(?,?,'local-operator','operator','quarantine-recovery','committed',?)""",
                       (uuid4().hex, now, f"recovered from backup catalog sha256 {source} without current state: "
                        f"{disabled} principals disabled without recovery holds; all sessions revoked; quarantined"))
            db.execute("UPDATE sessions SET revoked=COALESCE(revoked,?)", (now,))
            db.execute("UPDATE principals SET enabled=0")
            db.execute("DELETE FROM recovery_holds")
            db.execute("DELETE FROM research_principals")
            db.execute("DELETE FROM rate_windows")
        integrity(output / CATALOG)
        return validate_state(output)


def issue_role(root: Path, subject: str, role: str, output: Path) -> None:
    """Provision a new principal, or rotate an enabled one with its recorded role.

    A disabled principal, whether held after seeding or restore or revoked by an operator, is
    rejected here and stays disabled: reactivation needs reinstate_role.
    """
    from enterprise.catalog import Catalog

    Catalog.validate_issuance(subject, role)
    _hand_off(root, output, lambda catalog, deliver: catalog.rotate(subject, role, deliver=deliver))


def reinstate_role(root: Path, subject: str, role: str, output: Path, *, basis: str, authorization: str,
                   rationale: str) -> None:
    """Explicitly reinstate one disabled principal with its recorded role and a recorded authorization."""
    from enterprise.catalog import Catalog

    Catalog.validate_issuance(subject, role)
    Catalog.validate_reinstatement(basis, authorization, rationale)
    _hand_off(root, output, lambda catalog, deliver: catalog.reinstate(
        subject, role, basis=basis, authorization=authorization, rationale=rationale, deliver=deliver))


def revoke_role(root: Path, subject: str) -> None:
    """Disable one principal and end its sessions. Only an explicit administrative reinstatement re-enables it.

    Like every state command, this needs the service stopped, which already ends all access. The principal is
    disabled before the service starts again.
    """
    from enterprise.catalog import Catalog

    with lock_state(root):
        validate_state(root)
        require_operational(root)
        Catalog(file_in(root, CATALOG)).revoke(subject)


def _hand_off(root: Path, output: Path, issue) -> None:
    """Prepare, publish exclusively, then activate: see enterprise.catalog.hand_off."""
    from enterprise.catalog import Catalog, hand_off

    with lock_state(root):
        validate_state(root)
        require_operational(root)
        if output.suffix != ".token" or output.parent.resolve() == root.resolve():
            raise RuntimeError("Use a new .token file in a separate private handoff directory.")
        catalog = Catalog(file_in(root, CATALOG))
        hand_off(catalog, output, lambda deliver: issue(catalog, deliver))


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    tasks = cli.add_subparsers(dest="action", required=True)
    for action, paths in {"seed": ("catalog", "ledger", "evidence", "target"),
                          "backup": ("source", "target")}.items():
        cmd = tasks.add_parser(action)
        for path in paths:
            cmd.add_argument(path, type=Path)
    issue = tasks.add_parser("issue")
    issue.add_argument("root", type=Path)
    issue.add_argument("subject")
    issue.add_argument("role")
    issue.add_argument("output", type=Path)
    reinstate = tasks.add_parser("reinstate", help="Explicitly re-enable one disabled principal with its recorded role.")
    for name in ("root", "subject", "role", "output"):
        reinstate.add_argument(name, type=Path if name in ("root", "output") else str)
    reinstate.add_argument("--basis", required=True, choices=("recovery-hold", "administrative-disable"))
    reinstate.add_argument("--authorization", required=True, help="Reference to the recorded approval.")
    reinstate.add_argument("--rationale", required=True)
    revoke = tasks.add_parser("revoke", help="Disable one principal and end its sessions.")
    revoke.add_argument("root", type=Path)
    revoke.add_argument("subject")
    recover = tasks.add_parser("recover", help="Rebuild a quarantined copy of lost state from a backup; "
                                               "it can never issue credentials.")
    recover.add_argument("backup", type=Path)
    recover.add_argument("target", type=Path)
    args = vars(cli.parse_args())
    task = args.pop("action")
    os.umask(0o077)
    if task == "issue":
        issue_role(**args)
        return
    if task == "reinstate":
        reinstate_role(**args)
        return
    if task == "revoke":
        revoke_role(**args)
        return
    operation = {"seed": initialize_release, "backup": backup_state, "recover": recover_state}[task]
    print(json.dumps(operation(*args.values()), sort_keys=True))


if __name__ == "__main__":
    main()
