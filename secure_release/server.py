"""Fixed operational entry point for the private Linux image."""
from __future__ import annotations

import os
from pathlib import Path
import platform
import sqlite3

from secure_release.state import STATE, catalog_status, lock_state, require_operational, validate_state

SQLITE_SOURCE = "2026-12-07 14:18:39 c63252be05c68d554991a6c822b67595ea358916c16f2c27d1c611000e56a985"


def sqlite_runtime() -> dict:
    from contextlib import closing
    import _sqlite3

    with closing(sqlite3.connect(":memory:")) as db:
        version, source_id = db.execute("SELECT sqlite_version(), sqlite_source_id()").fetchone()
        options = [row[0] for row in db.execute("PRAGMA compile_options")]
    return {"version": version, "source_id": source_id, "compile_options": options,
            "python": platform.python_version(), "python_binding": _sqlite3.__file__,
            "library_mapping": sorted({line.split()[-1] for line in Path("/proc/self/maps").read_text().splitlines()
                                       if "libsqlite3.so" in line}) if platform.system() == "Linux" else []}


def require_sqlite() -> None:
    info = sqlite_runtime()
    if (info["source_id"] != SQLITE_SOURCE or info["version"] != sqlite3.sqlite_version
            or not {"THREADSAFE=1", "DEFAULT_WAL_SYNCHRONOUS=2"}.issubset(info["compile_options"])):
        raise RuntimeError("Expected patched SQLite 3.55.0 and its release compile options.")


def configure() -> None:
    if os.environ.get("GOVERNED_RAG_PROFILE", "operation08") != "operation08":
        raise RuntimeError("Only the Operation 08 SQLite profile is permitted.")
    if os.environ.get("EMBEDDING_BACKEND", "local") != "local":
        raise RuntimeError("Only local retrieval is supported.")
    forbidden = ("OP07_MODE", "OP07_APPROVED", "OP08_APPROVED", "OPENAI_API_KEY",
                 "ANTHROPIC_API_KEY", "OP07_OPENAI_KEY_FILE", "OP07_ANTHROPIC_KEY_FILE",
                 "GOVERNED_RAG_IDENTITY_FILE", "GOVERNED_RAG_RESEARCH_DIR",
                 "GOVERNED_RAG_COMPLETION_APPROVAL_SHA256")
    if any(os.environ.get(name) for name in forbidden):
        raise RuntimeError("Unsupported hosted, legacy identity or research settings.")
    os.environ["GOVERNED_RAG_RELEASE"] = "1"
    os.environ["GOVERNED_RAG_PROFILE"] = "operation08"


def main() -> None:
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("The operational image requires Linux amd64.")
    os.umask(0o077)
    configure()
    require_sqlite()
    with lock_state(STATE):
        validate_state(STATE, require_mount=True)
        require_operational(STATE)  # Never serve a backup copy or a quarantined recovery.

        from api.main import app
        from fastapi import HTTPException
        import uvicorn

        if "RAG_ENTRA_CONFIG" in os.environ:
            if os.environ["RAG_ENTRA_CONFIG"] != "/run/entra":
                raise RuntimeError("Expected the fixed Entra configuration mount.")
            from enterprise.entra_web import configure_entra
            configure_entra(app, Path("/run/entra"))

        @app.get("/ready", include_in_schema=False)
        def ready():
            try:
                catalog_status(STATE)
            except (OSError, RuntimeError, sqlite3.Error):
                raise HTTPException(503, "Operational state unavailable.") from None
            return {"status": "ready"}

        # compose.yaml gives the name that only the inner network has. An outbound network must not lead to the API.
        uvicorn.run(app, host=os.environ.get("RAG_API_LISTEN", "127.0.0.1"), port=8000, workers=1, interface="asgi3",
                    http="h11", ws="none", proxy_headers=False, server_header=False,
                    access_log=False, limit_concurrency=32, timeout_keep_alive=5,
                    timeout_graceful_shutdown=30)


if __name__ == "__main__":
    main()
