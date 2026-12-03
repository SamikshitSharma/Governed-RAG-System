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
CORPUS = "alder-circuit-enterprise-v2.0.0"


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


def catalog_status(root: Path) -> int:
    with database(file_in(root, CATALOG)) as db:
        row = db.execute("SELECT generation,corpus FROM catalog_state WHERE id=1").fetchone()
        if row is None or row[0] < 1 or row[1] != CORPUS:
            raise RuntimeError("Expected a populated synthetic operational catalog.")
        if not db.execute("SELECT 1 FROM versions LIMIT 1").fetchone():
            raise RuntimeError("The operational catalog has no known version history.")
        return row[0]


def read_research(root: Path) -> dict:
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


def reset_sessions(catalog: Path) -> None:
    with database(catalog, "rw") as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE sessions SET revoked=COALESCE(revoked,?)", (time.time(),))
        db.execute("UPDATE principals SET enabled=0")
        db.execute("DELETE FROM research_principals")
        db.execute("DELETE FROM rate_windows")


def initialize_release(source_catalog: Path, source_ledger: Path, evidence: Path, target: Path) -> dict:
    projection = load_projection(evidence)
    # Call only with the synthetic sources and a quiescent authoritative ledger.
    with new_directory(target) as output:
        before = ledger_fingerprint(source_ledger)
        snapshot(source_catalog, output / CATALOG)
        snapshot(source_ledger, output / LEDGER)
        if ledger_fingerprint(source_ledger) != before or ledger_fingerprint(output / LEDGER) != before:
            raise RuntimeError("The authoritative provider ledger changed during handoff.")
        reset_sessions(output / CATALOG)
        (output / RESEARCH).write_text(json.dumps(projection, ensure_ascii=False), encoding="utf-8")
        marker = {"schema": 1, "operational_profile": "offline-only", "instance_id": uuid4().hex, "ledger_sha256": before,
                  "research_sha256": sha256(output / RESEARCH)}
        (output / MARKER).write_text(json.dumps(marker), encoding="utf-8")
        return validate_state(output)


def backup_state(source: Path, target: Path) -> dict:
    with lock_state(source), new_directory(target) as output:
        before = validate_state(source)
        for name in (CATALOG, LEDGER):
            snapshot(file_in(source, name), output / name)
        for name in (MARKER, RESEARCH):
            shutil.copyfile(file_in(source, name), output / name)
        after = validate_state(output)
        if before != after:
            raise RuntimeError("Release state changed during backup.")
        manifest = {name: sha256(output / name) for name in (CATALOG, LEDGER, MARKER, RESEARCH)}
        (output / "backup-sha256.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return after


def restore_catalog(backup: Path, current: Path, target: Path) -> dict:
    """Restore into a new directory while the current operational service is stopped."""
    with lock_state(current), new_directory(target) as output:
        current_marker = validate_state(current)
        previous_marker = validate_state(backup)
        manifest = json.loads(file_in(backup, "backup-sha256.json").read_text(encoding="utf-8"))
        for name in (CATALOG, LEDGER, MARKER, RESEARCH):
            if manifest[name] != sha256(file_in(backup, name)):
                raise RuntimeError("Backup file verification failed.")
        if any(previous_marker[key] != current_marker[key] for key in ("instance_id", "research_sha256")):
            raise RuntimeError("The backup belongs to a different release instance.")
        snapshot(file_in(backup, CATALOG), output / CATALOG)
        snapshot(file_in(current, LEDGER), output / LEDGER)
        shutil.copyfile(file_in(current, RESEARCH), output / RESEARCH)
        shutil.copyfile(file_in(current, MARKER), output / MARKER)
        # Keep the available newer catalog, including its audit and revocation history.
        snapshot(file_in(current, CATALOG), output / "pre-restore-catalog.sqlite")
        reset_sessions(output / CATALOG)
        return validate_state(output)


def issue_role(root: Path, subject: str, role: str, output: Path) -> None:
    from enterprise.catalog import Catalog

    with lock_state(root):
        validate_state(root)
        if output.suffix != ".token" or output.parent.resolve() == root.resolve():
            raise RuntimeError("Use a new .token file in a separate private handoff directory.")
        with output.open("x", encoding="ascii") as token:
            token.write(Catalog(file_in(root, CATALOG)).rotate(subject, role))
            token.flush()
            os.fsync(token.fileno())


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    tasks = cli.add_subparsers(dest="action", required=True)
    for action, paths in {"seed": ("catalog", "ledger", "evidence", "target"),
                          "backup": ("source", "target"),
                          "restore": ("backup", "current", "target")}.items():
        cmd = tasks.add_parser(action)
        for path in paths:
            cmd.add_argument(path, type=Path)
    issue = tasks.add_parser("issue")
    issue.add_argument("root", type=Path)
    issue.add_argument("subject")
    issue.add_argument("role")
    issue.add_argument("output", type=Path)
    args = vars(cli.parse_args())
    task = args.pop("action")
    os.umask(0o077)
    if task == "issue":
        issue_role(**args)
        return
    operation = {"seed": initialize_release, "backup": backup_state, "restore": restore_catalog}[task]
    print(json.dumps(operation(*args.values()), sort_keys=True))


if __name__ == "__main__":
    main()
