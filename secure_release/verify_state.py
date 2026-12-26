"""Run against the pinned API image with disposable state mounted on Linux."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Barrier
import time
from unittest.mock import patch

from enterprise.catalog import Catalog, Source, hash_bytes
from secure_release.server import require_sqlite, sqlite_runtime
from secure_release.state import (
    CATALOG, LEDGER, MARKER, backup_state, database, file_in, integrity, ledger_fingerprint,
    local_mount, recover_state, restore_catalog, snapshot, validate_state,
)


def main(base: Path) -> None:
    require_sqlite()
    assert local_mount(base), "Use an actual mounted Linux ext4/XFS test volume."
    root = base / "live"
    live = Catalog(root / CATALOG)
    live.initialize()
    admin = live.rotate("op08-phase1-test-admin", "admin")
    admin_actor = live.authenticate(hash_bytes(admin.encode()))
    original_generation = validate_state(root)["generation"]
    original_ledger = ledger_fingerprint(root / LEDGER)
    source = Source("linux-rehearsal.txt", "Local recovery fixture", "public", "test", "2026-12-04", None,
                    b"First verified paragraph.")
    gate = Barrier(5)
    created = []

    def reader():
        gate.wait(timeout=10)
        for _ in range(30):
            with live.transaction() as conn:
                assert conn.execute("SELECT count(*) FROM documents").fetchone()[0] > 0

    def writer(worker):
        item = Source(f"linux-rehearsal-{worker}.txt", source.title, source.authority, source.scope,
                      source.effective, source.expires, source.raw)
        gate.wait(timeout=10)
        for counter in range(5):
            conn = live.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT INTO rate_windows VALUES(?,?,1)", (f"test-writer-{worker}", counter))
                conn.commit()
            finally:
                conn.close()
        created.append(live.mutate(admin_actor, "create", f"lin-{worker}", source=item))

    def checkpointer():
        gate.wait(timeout=10)
        with closing(live.connect()) as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            return [tuple(conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()) for _ in range(25)]

    with ThreadPoolExecutor(max_workers=5) as pool:
        checkpoints = pool.submit(checkpointer)
        jobs = [pool.submit(reader) for _ in range(2)] + [pool.submit(writer, i) for i in range(2)]
        for future in jobs:
            future.result(timeout=40)
        results = checkpoints.result(timeout=40)
    assert len(created) == 2
    doc = created[0]
    replacement = Source("linux-rehearsal-replaced.txt", source.title, source.authority, source.scope, source.effective,
                         source.expires, b"Replacement paragraph.")
    change = live.mutate(admin_actor, "replace", "lin-replace", doc=doc["document_id"], version=doc["version_id"],
                         source=replacement)
    live.mutate(admin_actor, "delete", "lin-delete", doc=change["document_id"], version=change["version_id"])
    with live.transaction() as conn:
        assert conn.execute("SELECT deleted FROM documents WHERE id=?", (doc["document_id"],)).fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM versions WHERE doc_id=?", (doc["document_id"],)).fetchone()[0] == 2

    actors = [live.authenticate(hash_bytes(live.rotate(f"op08-phase1-denied-{i}", "public").encode()))
              for i in range(8)]
    freeze_time = time.time()
    jobs = [(actor, f"phase1-denial-{i}-{j}") for i, actor in enumerate(actors) for j in range(5)]
    with patch("enterprise.catalog.time.time", return_value=freeze_time):
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda args: live.audit_denied_mutation(*args), jobs))
        live.rate(admin_actor, "mutation", 1, 1)
    with live.transaction() as conn:
        sample_counts = [r[0] for r in conn.execute(
            "SELECT count(*) FROM mutations WHERE request_id LIKE 'phase1-denial-%' GROUP BY actor")]
    assert sum(sample_counts) == 12 and max(sample_counts) <= 2

    child_code = """import sqlite3,sys,time
db=sqlite3.connect(sys.argv[1])
db.execute('BEGIN IMMEDIATE')
db.execute("INSERT INTO rate_windows VALUES('interrupted-uncommitted', 1, 1)")
print("transaction-started",flush=True)
time.sleep(60)
"""
    with subprocess.Popen([sys.executable, "-c", child_code, str(root / CATALOG)],
                          stdout=subprocess.PIPE, text=True) as child:
        assert child.stdout.readline().strip() == "transaction-started"
        child.kill()
        assert child.wait(timeout=8) == -9
    with live.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM rate_windows WHERE bucket='interrupted-uncommitted'").fetchone()[0] == 0
    recovery_token = live.rotate("op08-phase1-recovery", "public")
    recovery_digest = hashlib.sha256(recovery_token.encode()).hexdigest()
    assert live.authenticate(recovery_digest)
    mark = backup_state(root, base / "backup")
    live.revoke("op08-phase1-recovery")
    with database(root / LEDGER, "rw") as conn, conn:
        conn.execute("""INSERT INTO calls(provider,model,phase,scope,estimated,charged,result)
                     VALUES('openai','synthetic-test-no-request','test','development',7,7,'complete')""")
    marker_path = file_in(root, MARKER)
    marker = json.loads(marker_path.read_text())
    latest_ledger = ledger_fingerprint(root / LEDGER)
    assert latest_ledger != original_ledger
    marker_path.write_text(json.dumps({**marker, "ledger_sha256": latest_ledger}))
    # Operational restore is disabled in this release; recovery yields a quarantined copy only.
    try:
        restore_catalog(base / "backup", root, base / "restored")
    except RuntimeError:
        pass
    else:
        raise AssertionError("Operational restore must be refused.")
    assert not (base / "restored").exists()
    recovered = recover_state(base / "backup", base / "recovered")
    recovered_db = Catalog(base / "recovered" / CATALOG)
    assert recovered["generation"] == mark["generation"] > original_generation
    assert recovered_db.authenticate(recovery_digest) is None
    assert recovered_db.authenticate(hash_bytes(admin.encode())) is None
    try:
        recovered_db.rotate("op08-phase1-recovery", "public")
    except Catalog.RecoveryQuarantined:
        pass
    else:
        raise AssertionError("A recovered copy must never issue credentials.")
    with database(root / CATALOG) as conn:
        assert conn.execute("SELECT revoked FROM sessions WHERE digest=?", (recovery_digest,)).fetchone()[0]
    for name in (CATALOG, LEDGER):
        integrity(base / "recovered" / name)

    print(json.dumps({"sqlite": sqlite_runtime(), "readers": 2, "writers": 2, "checkpoints": len(results),
                      "commits": 10, "lifecycle": ["create", "replace", "delete"], "denial_samples": sum(sample_counts),
                      "admin_quota_preserved": True, "interrupted_write_rolled_back": True,
                      "integrity": "ok", "operational_restore_refused": True,
                      "recovery_quarantined_without_credentials": True, "old_tokens_rejected": True},
                     indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
