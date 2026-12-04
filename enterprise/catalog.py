"""Transactional operational catalog. Historic versions never enter active retrieval."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from uuid import uuid4

from authorization import permits
from config import BASE_DIR, RELEASE_MODE, ROLES_CONFIG, get_roles_for_authority
from embeddings import EmbeddingGenerator
from modern_rag.index import PREPROCESSING, unit
from modern_rag.providers import DIMENSIONS, EMBED

RUNTIME = Path("/state") if RELEASE_MODE else BASE_DIR.parent / ".operation-08-runtime"
DATABASE = RUNTIME / "catalog-v1.sqlite"
MAX_BYTES = 24 * 1024
MAX_CHUNKS = 20
MAX_ACTIVE_CHUNKS = 1024
LOCAL_MODEL = "signed-token-hash-v1"
APPROVED_PROVENANCE = "alder-circuit-authored-synthetic-v2"
_ID = r"[0-9a-f]{32}"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,114}\.txt", re.I)
_INVALID_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SESSION_TTL = 8 * 3600

_SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog_state(
    id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL, corpus TEXT NOT NULL,
    snapshot_sha TEXT, dense_model TEXT, dense_dimension INTEGER, preprocessing TEXT, local_model TEXT NOT NULL
);
INSERT OR IGNORE INTO catalog_state VALUES(1,0,'op08-operational-v1',NULL,NULL,NULL,NULL,'signed-token-hash-v1');
CREATE TABLE IF NOT EXISTS principals(
    subject TEXT PRIMARY KEY, role TEXT NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1))
);
CREATE TABLE IF NOT EXISTS research_principals(
    subject TEXT PRIMARY KEY REFERENCES principals(subject)
);
CREATE TABLE IF NOT EXISTS sessions(
    digest TEXT PRIMARY KEY, subject TEXT NOT NULL REFERENCES principals(subject), issued REAL NOT NULL,
    expires REAL NOT NULL, revoked REAL
);
CREATE TABLE IF NOT EXISTS documents(
    id TEXT PRIMARY KEY, name_key TEXT NOT NULL, current_version TEXT, deleted INTEGER NOT NULL CHECK(deleted IN (0,1)),
    created_by TEXT NOT NULL, created_at REAL NOT NULL, modified_by TEXT NOT NULL, modified_at REAL NOT NULL,
    FOREIGN KEY(id,current_version) REFERENCES versions(doc_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS active_filename ON documents(name_key) WHERE deleted=0;
CREATE TABLE IF NOT EXISTS versions(
    id TEXT PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES documents(id), predecessor TEXT,
    filename TEXT NOT NULL, title TEXT NOT NULL, checksum TEXT NOT NULL, authority TEXT NOT NULL, acl TEXT NOT NULL,
    provenance TEXT NOT NULL, scope TEXT NOT NULL, effective TEXT NOT NULL, expires TEXT,
    series TEXT, source_version TEXT, supersedes_source_version TEXT,
    owner TEXT NOT NULL, created_at REAL NOT NULL, chunk_count INTEGER NOT NULL CHECK(chunk_count>0),
    content BLOB NOT NULL, UNIQUE(doc_id,id),
    FOREIGN KEY(doc_id,predecessor) REFERENCES versions(doc_id,id)
);
CREATE TABLE IF NOT EXISTS chunks(
    version_id TEXT NOT NULL REFERENCES versions(id), pos INTEGER NOT NULL,
    body TEXT NOT NULL, checksum TEXT NOT NULL, local_vector TEXT NOT NULL, dense_vector TEXT,
    PRIMARY KEY(version_id,pos)
);
CREATE TABLE IF NOT EXISTS mutations(
    seq INTEGER PRIMARY KEY, request_id TEXT NOT NULL, at REAL NOT NULL, actor TEXT NOT NULL, role TEXT NOT NULL,
    action TEXT NOT NULL, document_id TEXT, version_id TEXT, previous_authority TEXT, resulting_authority TEXT,
    result TEXT NOT NULL, reason TEXT
);
CREATE INDEX IF NOT EXISTS mutation_denial_samples ON mutations(seq) WHERE action='mutation-denied';
CREATE TABLE IF NOT EXISTS rate_windows(
    bucket TEXT NOT NULL, window INTEGER NOT NULL, requests INTEGER NOT NULL, PRIMARY KEY(bucket,window)
);
"""


class Rejected(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class Principal:
    subject: str
    role: str
    session_digest: str
    research: bool = False


@dataclass(frozen=True)
class Source:
    filename: str
    title: str
    authority: str
    scope: str
    effective: str
    expires: str | None
    raw: bytes
    provenance: str = "operator-synthetic-local"
    series: str | None = None
    source_version: str | None = None
    supersedes_source_version: str | None = None


def hash_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def short_text(value: str, cap: int) -> str:
    value = unicodedata.normalize("NFC", value.strip())
    if not value or len(value) > cap or not value.isprintable():
        raise Rejected(422, "invalid-metadata")
    return value


def filename(value: str) -> str:
    name = short_text(value, 120)
    if not _NAME.fullmatch(name) or ".." in name or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", name.split(".",1)[0]):
        raise Rejected(415, "plain-text-filename-required")
    return name


def dates(effective: str, expires: str | None) -> tuple[str, str | None]:
    try:
        start = date.fromisoformat(effective).isoformat()
        end = date.fromisoformat(expires).isoformat() if expires else None
        if end and end <= start:
            raise ValueError
    except (ValueError, TypeError):
        raise Rejected(422, "invalid-effective-dates") from None
    return start, end


def prepare_text(raw: bytes) -> list[str]:
    """The finite UTF-8 parser accepts neither containers nor active formats."""
    if not raw or len(raw) > MAX_BYTES:
        raise Rejected(413, "file-size-limit")
    try:
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeError:
        raise Rejected(415, "valid-utf8-text-required") from None
    if _INVALID_TEXT.search(text) or text.lstrip().lower().startswith(("%pdf-", "mz", "<?xml", "<!doctype html", "<html")):
        raise Rejected(415, "plain-text-content-required")
    paragraphs = [p.strip() for p in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n").replace("\r", "\n")) if p.strip()]
    if not paragraphs or not any(c.isalnum() for c in text):
        raise Rejected(422, "empty-document")
    if len(paragraphs) > MAX_CHUNKS or any(len(p.encode("utf-8")) > 1_500 for p in paragraphs):
        raise Rejected(422, "section-or-chunk-limit")
    return paragraphs


def active() -> bool:
    import os
    return os.getenv("GOVERNED_RAG_PROFILE") == "operation08"


class Catalog:
    def __init__(self, file: Path | None = None):
        self.file = file or DATABASE

    def connect(self):
        target = self.file.absolute().as_uri() + "?mode=rw" if RELEASE_MODE else self.file
        db = sqlite3.connect(target, uri=RELEASE_MODE, timeout=2, isolation_level=None, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def initialize(self):
        if not RELEASE_MODE:
            self.file.parent.mkdir(parents=True, exist_ok=True)
        db = self.connect()
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "\nCOMMIT;")
        finally:
            db.close()

    @contextmanager
    def transaction(self, *, write=False):
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def identity(db, digest: str) -> Principal | None:
        now = time.time()
        entry = db.execute(
            """SELECT p.subject,p.role,EXISTS(SELECT 1 FROM research_principals rp WHERE rp.subject=p.subject) research
               FROM sessions s JOIN principals p USING(subject)
               WHERE digest=? AND revoked IS NULL AND p.enabled=1 AND issued<=? AND expires>?
                 AND expires-issued<=?""", (digest, now, now, _SESSION_TTL)
        ).fetchone()
        if not entry or entry["role"] not in ROLES_CONFIG["roles"]:
            return None
        return Principal(entry["subject"], entry["role"], digest, bool(entry["research"]))

    def authenticate(self, digest: str) -> Principal | None:
        with self.transaction() as db:
            return self.identity(db, digest)

    def rotate(self, subject: str, role: str, ttl: int = _SESSION_TTL, *, research=False):
        if not re.fullmatch(r"op08-[a-z0-9-]{1,32}", subject) or role not in ROLES_CONFIG["roles"] or not 1 <= ttl <= _SESSION_TTL:
            raise ValueError("Invalid principal or credential lifetime.")
        if research and role not in {"engineering", "manager", "auditor", "admin"}:
            raise ValueError("This role is ineligible for hosted research.")
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self.transaction(write=True) as db:
            db.execute("INSERT INTO principals(subject,role,enabled) VALUES(?,?,1) "
                       "ON CONFLICT(subject) DO UPDATE SET role=excluded.role,enabled=1", (subject, role))
            db.execute("DELETE FROM research_principals WHERE subject=?", (subject,))
            if research:
                db.execute("INSERT INTO research_principals VALUES(?)", (subject,))
            db.execute("UPDATE sessions SET revoked=? WHERE subject=? AND revoked IS NULL", (now, subject))
            db.execute("INSERT INTO sessions VALUES(?,?,?,?,NULL)", (hash_bytes(token.encode("ascii")), subject, now, now + ttl))
            self.audit(db, "local-operator", "operator", uuid4().hex, "rotate-principal", reason=subject)
        return token

    def revoke(self, subject: str, *, digest=None, request_id=None):
        with self.transaction(write=True) as db:
            now = time.time()
            if digest is None:
                db.execute("UPDATE principals SET enabled=0 WHERE subject=?", (subject,))
                db.execute("UPDATE sessions SET revoked=? WHERE subject=? AND revoked IS NULL", (now, subject))
                self.audit(db, "local-operator", "operator", uuid4().hex, "revoke-principal", reason=subject)
            else:
                actor = self.identity(db, digest)
                self.check_principal(actor, subject)
                db.execute("UPDATE sessions SET revoked=? WHERE digest=?", (now, digest))
                self.audit(db, subject, actor.role, request_id, "sign-out")

    @staticmethod
    def check_principal(actor, subject):
        if not actor or actor.subject != subject:
            raise Rejected(401, "session-inactive")

    def rate(self, actor: Principal, name: str, per_actor: int, global_limit: int):
        current = int(time.time() // 60)
        with self.transaction(write=True) as db:
            if self.identity(db, actor.session_digest) != actor:
                raise Rejected(401, "session-inactive")
            db.execute("DELETE FROM rate_windows WHERE window<?", (current - 1,))
            for key, limit in ((name, global_limit), (f"{name}:{actor.subject}", per_actor)):
                count = db.execute(
                    """INSERT INTO rate_windows VALUES(?,?,1) ON CONFLICT(bucket,window)
                       DO UPDATE SET requests=requests+1 RETURNING requests""", (key, current)
                ).fetchone()[0]
                if count > limit:
                    raise Rejected(429, "request-rate-limit")

    def audit_denied_mutation(self, actor: Principal, request_id: str) -> None:
        current = int(time.time() // 60)
        bucket = "mutation-denial"
        principal = f"{bucket}:{actor.subject}"

        def has_capacity(db):
            counts = dict(db.execute(
                "SELECT bucket,requests FROM rate_windows WHERE window=? AND bucket IN (?,?)",
                (current, bucket, principal),
            ))
            return counts.get(bucket, 0) < 12 and counts.get(principal, 0) < 2

        # Once a budget is exhausted, avoid taking the catalog's write lock.
        with self.transaction() as db:
            if not has_capacity(db):
                return
        with self.transaction(write=True) as db:
            current = int(time.time() // 60)
            if not has_capacity(db) or self.identity(db, actor.session_digest) != actor:
                return
            db.execute("DELETE FROM rate_windows WHERE window<? AND (bucket=? OR bucket LIKE 'mutation-denial:%')",
                       (current - 1, bucket))
            db.executemany(
                """INSERT INTO rate_windows VALUES(?,?,1) ON CONFLICT(bucket,window)
                   DO UPDATE SET requests=requests+1""",
                ((bucket, current), (principal, current)),
            )
            self.audit(db, actor.subject, actor.role, request_id, "mutation-denied",
                       result="rejected", reason="operation-not-permitted")
            db.execute("""DELETE FROM mutations WHERE action='mutation-denied' AND seq <= (
                              SELECT seq FROM mutations WHERE action='mutation-denied'
                              ORDER BY seq DESC LIMIT 1 OFFSET 512
                          )""")

    @staticmethod
    def audit(db, actor, role, request_id, action, doc=None, version=None, prior=None, new=None,
              result="committed", reason=None):
        db.execute(
            """INSERT INTO mutations(request_id,at,actor,role,action,document_id,version_id,
               previous_authority,resulting_authority,result,reason) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (request_id, time.time(), actor, role, action, doc, version, prior, new, result, reason),
        )

    @staticmethod
    def insert_version(db, doc, source, owner, predecessor=None, dense=None, version=None):
        name = filename(source.filename)
        title, scope = short_text(source.title, 160), short_text(source.scope, 160)
        start, end = dates(source.effective, source.expires)
        if source.authority not in ROLES_CONFIG["authorities"]:
            raise Rejected(422, "invalid-authority")
        texts = prepare_text(source.raw)
        if dense is not None and (source.provenance != APPROVED_PROVENANCE or len(dense) != len(texts)):
            raise Rejected(422, "invalid-dense-publication")
        # Always use the legacy local hash space. Its hosted mode is never used here.
        embedder = EmbeddingGenerator(local_dimension=256)
        rows = []
        for pos, text in enumerate(texts):
            local = embedder._generate_local_embedding(text)
            learned = unit(dense[pos], DIMENSIONS) if dense is not None else None
            rows.append((pos, text, hash_bytes(text.encode()), json.dumps(local),
                         json.dumps(learned) if learned is not None else None))
        version = version or uuid4().hex
        db.execute("""INSERT INTO versions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (version, doc, predecessor, name, title, hash_bytes(source.raw), source.authority,
                    json.dumps(get_roles_for_authority(source.authority)), source.provenance, scope,
                    start, end, source.series, source.source_version, source.supersedes_source_version,
                    owner, time.time(), len(rows), source.raw))
        db.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?)", ((version, *row) for row in rows))
        return version

    def mutate(self, actor: Principal, action: str, request_id: str, *, doc=None, version=None,
               source=None, authority=None):
        if action not in {"create", "replace", "reclassify", "delete"}:
            raise Rejected(422, "invalid-operation")
        try:
            with self.transaction(write=True) as db:
                if self.identity(db, actor.session_digest) != actor:
                    raise Rejected(401, "session-inactive")
                if actor.role != "admin":
                    raise Rejected(403, "operation-not-permitted")
                now = time.time()
                prior = None
                if action == "create":
                    if not source or doc is not None or version is not None:
                        raise Rejected(422, "server-assigned-identity-required")
                    doc = uuid4().hex
                    db.execute("INSERT INTO documents VALUES(?,?,NULL,0,?,?,?,?)",
                               (doc, filename(source.filename).casefold(), actor.subject, now, actor.subject, now))
                else:
                    if not re.fullmatch(_ID, doc or "") or not re.fullmatch(_ID, version or ""):
                        raise Rejected(422, "document-and-version-required")
                    prior = db.execute("""SELECT v.* FROM documents d JOIN versions v ON v.id=d.current_version
                                          WHERE d.id=? AND d.deleted=0""", (doc,)).fetchone()
                    if not prior:
                        raise Rejected(404, "document-not-found")
                    if prior["id"] != version:
                        raise Rejected(409, "version-precondition-failed")
                target = version
                if action == "delete":
                    db.execute("UPDATE documents SET deleted=1,modified_by=?,modified_at=? WHERE id=?",
                               (actor.subject, now, doc))
                else:
                    if action == "reclassify":
                        source = Source(prior["filename"], prior["title"], authority, prior["scope"],
                                        prior["effective"], prior["expires"], prior["content"],
                                        series=prior["series"], source_version=prior["source_version"],
                                        supersedes_source_version=prior["supersedes_source_version"])
                    if not source or source.provenance == APPROVED_PROVENANCE:
                        raise Rejected(422, "operator-local-source-required")
                    target = self.insert_version(db, doc, source, actor.subject, predecessor=version)
                    db.execute("UPDATE documents SET current_version=?,name_key=?,modified_by=?,modified_at=? WHERE id=?",
                               (target, filename(source.filename).casefold(), actor.subject, now, doc))
                usage = db.execute("""SELECT COALESCE(SUM(v.chunk_count),0) FROM documents d
                                     JOIN versions v ON v.id=d.current_version WHERE d.deleted=0""").fetchone()[0]
                if usage > MAX_ACTIVE_CHUNKS:
                    raise Rejected(409, "active-catalog-capacity")
                db.execute("UPDATE catalog_state SET generation=generation+1 WHERE id=1")
                self.audit(db, actor.subject, actor.role, request_id, action, doc, target,
                           prior["authority"] if prior else None, None if action == "delete" else source.authority)
                return {"document_id": doc, "version_id": target,
                        "state": "deleted" if action == "delete" else "active"}
        except sqlite3.IntegrityError as error:
            # An unrelated integrity or audit trigger failure must not be logged as a duplicate.
            reason = "filename-or-identifier-conflict" if str(error).startswith("UNIQUE constraint failed") else "publication-rolled-back"
            rejection = Rejected(409 if reason.startswith("filename") else 503, reason)
        except Rejected as error:
            rejection = error
        with self.transaction(write=True) as db:
            self.audit(db, actor.subject, actor.role, request_id, action,
                       doc if re.fullmatch(_ID, doc or "") else None,
                       version if re.fullmatch(_ID, version or "") else None, result="rejected", reason=rejection.reason)
        raise rejection

    def inventory(self, actor: Principal):
        return self.inventory_snapshot(actor)[1]

    def inventory_snapshot(self, actor: Principal):
        with self.transaction() as db:
            if self.identity(db, actor.session_digest) != actor:
                raise Rejected(401, "session-inactive")
            generation = db.execute("SELECT generation FROM catalog_state WHERE id=1").fetchone()[0]
            rows = db.execute("""SELECT d.id document_id,v.id version_id,v.predecessor,v.filename,v.title,
                                 v.authority,v.acl,v.checksum,v.provenance,v.scope,v.effective,v.expires,v.chunk_count
                                 FROM documents d JOIN versions v ON v.id=d.current_version
                                 WHERE d.deleted=0 ORDER BY v.filename,d.id""")
            visible = [dict(r) | {"state": "active"} for r in rows if permits(actor.role, r["authority"], json.loads(r["acl"]))]
            return generation, visible

    def version_history(self, actor: Principal, document: str):
        with self.transaction() as db:
            if actor.role not in {"admin", "auditor"}:
                raise Rejected(403, "operation-not-permitted")
            generation, current = self._inspect_active(db, actor, document)
            rows = db.execute("""SELECT id version_id, predecessor, filename, title, authority, acl,
                                        provenance, scope, effective, expires, chunk_count, created_at
                                 FROM versions WHERE doc_id=? ORDER BY created_at DESC,id""", (document,))
            versions = []
            for row in rows:
                if permits(actor.role, row["authority"], json.loads(row["acl"])):
                    visible = {key: row[key] for key in row.keys() if key not in {"acl", "predecessor"}}
                    visible["state"] = "active" if row["version_id"] == current else "retired"
                    versions.append(visible)
                    if len(versions) == 101:
                        break
            return generation, {"versions": versions[:100], "has_more": len(versions) > 100}

    def citation(self, actor: Principal, chunk: str):
        document, version, position = chunk.split("_")
        with self.transaction() as db:
            generation, current = self._inspect_active(db, actor, document)
            if version != current:
                raise Rejected(404, "evidence-unavailable")
            row = db.execute("""SELECT v.title,v.filename,v.authority,v.provenance,c.body,c.checksum
                                FROM versions v JOIN chunks c ON c.version_id=v.id
                                WHERE v.id=? AND c.pos=?""", (version, int(position))).fetchone()
            if not row or hash_bytes(row["body"].encode()) != row["checksum"]:
                raise Rejected(404, "evidence-unavailable")
            return generation, {field: row[field] for field in ("title", "filename", "authority", "provenance", "body")}

    def _inspect_active(self, db, actor: Principal, document: str):
        if self.identity(db, actor.session_digest) != actor:
            raise Rejected(401, "session-inactive")
        current = db.execute("""SELECT v.id,v.authority,v.acl FROM documents d
                                JOIN versions v ON v.id=d.current_version WHERE d.id=? AND d.deleted=0""",
                             (document,)).fetchone()
        if not current or not permits(actor.role, current["authority"], json.loads(current["acl"])):
            raise Rejected(404, "evidence-unavailable")
        return db.execute("SELECT generation FROM catalog_state WHERE id=1").fetchone()[0], current["id"]

    def review_mutations(self, actor: Principal):
        with self.transaction() as db:
            if self.identity(db, actor.session_digest) != actor:
                raise Rejected(401, "session-inactive")
            if actor.role not in {"admin", "auditor"}:
                raise Rejected(403, "operation-not-permitted")
            return [dict(r) for r in db.execute("SELECT * FROM mutations ORDER BY seq DESC LIMIT 100")]

    def release_lock(self, actor: Principal, generation: int | None):
        db = self.connect()
        try:
            db.execute("PRAGMA busy_timeout=750")
            db.execute("BEGIN IMMEDIATE")
            if self.identity(db, actor.session_digest) != actor:
                raise Rejected(409, "query-snapshot-invalidated")
            if generation is not None:
                active = db.execute("SELECT generation FROM catalog_state WHERE id=1").fetchone()[0]
                if active != generation:
                    raise Rejected(409, "query-snapshot-invalidated")
            return db
        except BaseException:
            db.close()
            raise
