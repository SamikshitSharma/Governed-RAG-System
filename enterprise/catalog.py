"""Transactional operational catalog. Historic versions never enter active retrieval."""
from __future__ import annotations

import hashlib
import json
import os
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

DEFAULT_RUNTIME = BASE_DIR.parent / ".operation-08-runtime"


def _local_runtime() -> Path:
    """A local profile may select its own catalog directory; the release image always uses /state."""
    override = os.getenv("GOVERNED_RAG_CATALOG_RUNTIME")
    if not override:
        return DEFAULT_RUNTIME
    path = Path(override)
    if not path.is_absolute() or path.resolve() == DEFAULT_RUNTIME.resolve():
        raise RuntimeError("GOVERNED_RAG_CATALOG_RUNTIME must be an absolute, separate catalog directory.")
    return path


RUNTIME = Path("/state") if RELEASE_MODE else _local_runtime()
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
# Principals disabled by seeding or restore, as distinct from an operator's revocation. Either kind
# stays disabled until an explicit Catalog.reinstate naming the matching basis.
RECOVERY_HOLDS = """CREATE TABLE IF NOT EXISTS recovery_holds(
    subject TEXT PRIMARY KEY REFERENCES principals(subject),
    origin TEXT NOT NULL CHECK(origin IN ('seed','restore')), held_at REAL NOT NULL
)"""
_SCHEMA += RECOVERY_HOLDS + ";\n"
# Present, permanently, in identity state rebuilt from a backup alone (secure_release.state.recover_state):
# a backup cannot show later administrative decisions, so no credential can ever be issued, rotated or
# reinstated in such a state. Nothing in the application removes this row.
RECOVERY_QUARANTINE = """CREATE TABLE IF NOT EXISTS recovery_quarantine(
    id INTEGER PRIMARY KEY CHECK(id=1), opened_at REAL NOT NULL, source TEXT NOT NULL
)"""
_SCHEMA += RECOVERY_QUARANTINE + ";\n"
# One row for each governance decision on a question, committed before its response is released, and a second one if
# access or the catalog changed before the handoff. A row says what was decided, never that a client received it.
DECISIONS = """CREATE TABLE IF NOT EXISTS decisions(
    seq INTEGER PRIMARY KEY, query_id TEXT NOT NULL, event TEXT NOT NULL CHECK(event IN ('decided','invalidated')),
    at REAL NOT NULL, actor TEXT NOT NULL, role TEXT NOT NULL, policy_version TEXT NOT NULL,
    configuration_version TEXT NOT NULL, generation INTEGER NOT NULL,
    decision TEXT NOT NULL CHECK(decision IN ('answer','refuse','flag')), reason_code TEXT NOT NULL,
    evidence TEXT NOT NULL, UNIQUE(query_id,event), CHECK(event='decided' OR decision='refuse')
)"""
_SCHEMA += DECISIONS + ";\n"
# Only the oldest rows beyond this bound are removed, so the first remaining seq shows how many were.
MAX_DECISIONS = 100_000
REINSTATEMENT_BASES = ("recovery-hold", "administrative-disable")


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


def local_index(raw: bytes) -> list[tuple[int, str, str, str]]:
    """The complete local retrieval index of one version: position, text, checksum and stored vector of each chunk.

    It is a deterministic function of the content, so a stored index can be checked by rebuilding it.
    """
    # Always use the legacy local hash space. Its hosted mode is never used here.
    embedder = EmbeddingGenerator(local_dimension=256)
    return [(pos, text, hash_bytes(text.encode()), json.dumps(embedder._generate_local_embedding(text)))
            for pos, text in enumerate(prepare_text(raw))]


def stored_json(text, fault: str):
    """Parse a value kept in the catalog. A damaged one is a controlled refusal, never an unhandled error."""
    try:
        return json.loads(text)
    except (ValueError, TypeError, RecursionError):
        raise Rejected(503, fault) from None


def stored_roles(text) -> list[str]:
    """A record's access list. One that cannot be read authorizes nobody and withholds the whole view."""
    roles = stored_json(text, "access-list-unreadable")
    if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
        raise Rejected(503, "access-list-unreadable")
    return roles


def active() -> bool:
    return os.getenv("GOVERNED_RAG_PROFILE") == "operation08"


def publish_handoff(output: Path, token: str) -> None:
    """Publish a credential at output without replacing or deleting any file this attempt does not own.

    The token goes to a new, uniquely named private staging directory beside output (mode 0700, file 0600,
    exclusive creation), is written, flushed and synced, and is then hard-linked to output. os.link fails
    rather than replace an existing destination, so publication is exclusive on both Linux and Windows
    (NTFS). Filesystems without hard links fail closed: there is no copy or rename fallback. Cleanup only
    removes the staging entry this attempt created, recognized by its device and inode; output is never
    deleted, even after a later failure.
    """
    output = Path(output)
    staging = output.parent / f".handoff-{uuid4().hex}.staging"
    staging.mkdir(mode=0o700)
    staged = staging / "credential"
    owned = None
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(staged, flags, 0o600)
        try:
            info = os.fstat(descriptor)
            owned = (info.st_dev, info.st_ino)
            pending = memoryview(token.encode("ascii"))
            while pending:
                pending = pending[os.write(descriptor, pending):]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.link(staged, output)  # Exclusive publication: an existing destination raises FileExistsError.
        try:
            published = os.lstat(output)
            if (published.st_dev, published.st_ino) != owned:
                raise RuntimeError("The staged credential was replaced before publication.")
            _sync_directory(output.parent)
        except BaseException as failure:
            failure.add_note(f"{output.name} was published but never activated; it is void. Discard it before retrying.")
            raise
    finally:
        _remove_owned(staged, owned)
        try:
            staging.rmdir()
        except OSError:
            pass  # Never remove a staging directory that still holds something this attempt did not create.


def _sync_directory(directory: Path) -> None:
    if os.name == "nt":
        return  # Windows has no directory descriptor to sync; NTFS journals the new directory entry.
    descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _remove_owned(path: Path, owned) -> None:
    if owned is None:
        return
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if (info.st_dev, info.st_ino) == owned:
        os.unlink(path)


def hand_off(catalog: "Catalog", output: Path, issue) -> None:
    """Prepare, publish and activate one credential.

    issue(deliver) runs Catalog.rotate or Catalog.reinstate with deliver=deliver. The catalog changes and
    the audit row are prepared in an uncommitted write transaction, the token is published by
    publish_handoff, and only then does COMMIT activate the session. A failure before COMMIT rolls back every
    identity change, so delivery failure never revokes the prior credential, re-enables a principal or leaves
    an active undelivered session; nothing is compensated afterwards, so concurrent administrative changes
    are never overwritten. If COMMIT itself reports an error after publication, the session table decides
    deterministically: a live session means the activation committed; otherwise the published file is void
    (never activated, or already revoked by a later operation). A handoff file is valid only when this
    function returns.
    """
    published: list[str] = []

    def deliver(token: str) -> None:
        publish_handoff(output, token)
        published.append(hash_bytes(token.encode("ascii")))

    try:
        issue(deliver)
    except BaseException as failure:
        if not published:
            raise
        try:
            committed = catalog.session_active(published[0])
        except Exception:
            failure.add_note(f"The outcome is indeterminate: treat {output.name} as void and discard it, then rotate "
                             "the principal into a new file, which revokes any credential from this attempt.")
            raise failure
        if committed:
            return
        failure.add_note(f"{output.name} was published but never activated; it is void. Discard it before retrying.")
        raise


class Catalog:
    def __init__(self, file: Path | None = None):
        self.file = file or DATABASE

    def connect(self):
        target = self.file.absolute().as_uri() + "?mode=rw" if RELEASE_MODE else self.file
        db = sqlite3.connect(target, uri=RELEASE_MODE, timeout=2, isolation_level=None, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")  # A commit returns only after its write-ahead log is synced.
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

    class PrincipalDisabled(ValueError):
        """A disabled principal stays disabled until an explicit, authorized reinstate()."""

    @staticmethod
    def validate_issuance(subject: str, role: str, ttl: int = _SESSION_TTL, research=False) -> None:
        if not re.fullmatch(r"op08-[a-z0-9-]{1,32}", subject) or role not in ROLES_CONFIG["roles"] or not 1 <= ttl <= _SESSION_TTL:
            raise ValueError("Invalid principal or credential lifetime.")
        if research and role not in {"engineering", "manager", "auditor", "admin"}:
            raise ValueError("This role is ineligible for hosted research.")

    @staticmethod
    def validate_reinstatement(basis: str, authorization: str, rationale: str) -> None:
        if basis not in REINSTATEMENT_BASES:
            raise ValueError("State whether the principal is held for recovery or administratively disabled.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{2,63}", authorization or ""):
            raise ValueError("Reinstatement requires an authorization reference of 3-64 safe characters.")
        if not 8 <= len(rationale or "") <= 200 or not rationale.isprintable() or rationale != rationale.strip():
            raise ValueError("Reinstatement requires a single-line rationale of 8-200 characters.")

    def rotate(self, subject: str, role: str, ttl: int = _SESSION_TTL, *, research=False, deliver=None):
        """Issue a fresh credential and revoke the principal's earlier sessions.

        The first issuance provisions the principal with the stated role and research eligibility.
        Later rotations must restate both unchanged and only apply to an enabled principal: routine
        rotation never reassigns a role, changes research eligibility or reactivates a principal,
        whether it was disabled by an operator or held by seeding or restore.

        With deliver, the token is published inside the write transaction, after every change and the audit
        row, and the session only becomes usable when that transaction commits (see hand_off).
        """
        self.validate_issuance(subject, role, ttl, research)
        token = secrets.token_urlsafe(32)
        with self.transaction(write=True) as db:
            self._refuse_quarantined(db)
            entry = self._principal(db, subject)
            # Every check precedes the first write, so a rejected issuance changes nothing.
            if entry is None:
                action, prior = "provision-principal", "none"
                db.execute("INSERT INTO principals(subject,role,enabled) VALUES(?,?,1)", (subject, role))
                if research:
                    db.execute("INSERT INTO research_principals VALUES(?)", (subject,))
            else:
                self._same_role(entry, role)
                if bool(entry["research"]) != bool(research):
                    raise ValueError("Credential issuance cannot change research eligibility.")
                if entry["held"]:
                    raise Catalog.PrincipalDisabled("This principal is held after seeding or restore. "
                                                    "Reinstate it explicitly before issuing a credential.")
                if not entry["enabled"]:
                    raise Catalog.PrincipalDisabled("Routine rotation cannot reactivate a disabled principal.")
                action, prior = "rotate-principal", f"{role}/enabled"
            self._new_session(db, subject, token, ttl)
            # Principal state goes in the reason: the authority columns describe document classification.
            self.audit(db, "local-operator", "operator", uuid4().hex, action,
                       reason=f"{subject} {prior} -> {role}/enabled")
            if deliver:
                deliver(token)
        return token

    def reinstate(self, subject: str, role: str, *, basis: str, authorization: str, rationale: str,
                  ttl: int = _SESSION_TTL, deliver=None):
        """Re-enable one disabled principal, on an explicit and recorded authorization.

        The operator names the principal, restates its recorded role and states why it is disabled:
        "recovery-hold" for a principal held by seeding or restore, "administrative-disable" for one an
        operator revoked. A mismatch is rejected, so recovery cannot silently undo a revocation.
        Research eligibility is removed, never restored; earlier sessions stay revoked; the audit row
        records the basis, authorization reference and rationale.
        """
        self.validate_issuance(subject, role, ttl)
        self.validate_reinstatement(basis, authorization, rationale)
        token = secrets.token_urlsafe(32)
        with self.transaction(write=True) as db:
            self._refuse_quarantined(db)
            entry = self._principal(db, subject)
            if entry is None:
                raise ValueError("Only an existing disabled principal can be reinstated.")
            self._same_role(entry, role)
            if entry["enabled"]:
                raise ValueError("Only a disabled principal can be reinstated.")
            if (basis == "recovery-hold") != bool(entry["held"]):
                raise ValueError("The stated basis does not match why this principal is disabled.")
            db.execute("UPDATE principals SET enabled=1 WHERE subject=? AND enabled=0", (subject,))
            db.execute("DELETE FROM recovery_holds WHERE subject=?", (subject,))
            db.execute("DELETE FROM research_principals WHERE subject=?", (subject,))
            self._new_session(db, subject, token, ttl)
            self.audit(db, "local-operator", "operator", uuid4().hex, "reinstate-principal",
                       reason=f"{subject} {role}/disabled -> {role}/enabled basis={basis} "
                              f"authorization={authorization} research=not-restored rationale={rationale}")
            if deliver:
                deliver(token)
        return token

    class RecoveryQuarantined(PrincipalDisabled):
        """Identity state rebuilt from a backup alone is quarantined: it can never issue credentials."""

    @staticmethod
    def _refuse_quarantined(db):
        db.execute(RECOVERY_QUARANTINE)
        if db.execute("SELECT 1 FROM recovery_quarantine").fetchone():
            raise Catalog.RecoveryQuarantined(
                "This identity state was rebuilt from a backup alone and is quarantined: it cannot issue, "
                "rotate or reinstate credentials. Return to service from a new seed.")

    def session_active(self, digest: str) -> bool:
        """Whether a credential's session committed and is still live (used to settle a failed COMMIT)."""
        with self.transaction() as db:
            return self.identity(db, digest) is not None

    @staticmethod
    def _principal(db, subject):
        db.execute(RECOVERY_HOLDS)  # Catalogs seeded before recovery holds existed gain the empty table.
        return db.execute(
            """SELECT role,enabled,EXISTS(SELECT 1 FROM research_principals r WHERE r.subject=p.subject) research,
                      EXISTS(SELECT 1 FROM recovery_holds h WHERE h.subject=p.subject) held
               FROM principals p WHERE subject=?""", (subject,)).fetchone()

    @staticmethod
    def _same_role(entry, role):
        if entry["role"] != role:
            raise ValueError("Credential issuance cannot change a principal's role.")

    @staticmethod
    def _new_session(db, subject, token, ttl):
        now = time.time()
        db.execute("UPDATE sessions SET revoked=? WHERE subject=? AND revoked IS NULL", (now, subject))
        db.execute("INSERT INTO sessions VALUES(?,?,?,?,NULL)", (hash_bytes(token.encode("ascii")), subject, now, now + ttl))

    def revoke(self, subject: str, *, digest=None, request_id=None):
        with self.transaction(write=True) as db:
            now = time.time()
            if digest is None:
                if self._principal(db, subject) is None:
                    # A mistyped name must not look like a completed revocation.
                    raise ValueError("Only an existing principal can be revoked.")
                db.execute("UPDATE principals SET enabled=0 WHERE subject=?", (subject,))
                # An operator's revocation is administrative, even for a principal held after restore.
                db.execute("DELETE FROM recovery_holds WHERE subject=?", (subject,))
                db.execute("UPDATE sessions SET revoked=? WHERE subject=? AND revoked IS NULL", (now, subject))
                self.audit(db, "local-operator", "operator", uuid4().hex, "revoke-principal", reason=subject)
            else:
                actor = self.identity(db, digest)
                self.check_principal(actor, subject)
                db.execute("UPDATE sessions SET revoked=? WHERE digest=?", (now, digest))
                self.audit(db, subject, actor.role, request_id, "sign-out")

    @staticmethod
    def generation(db) -> int:
        row = db.execute("SELECT generation FROM catalog_state WHERE id=1").fetchone()
        if row is None:
            raise Rejected(503, "catalog-state-unavailable")
        return row[0]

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
        index = local_index(source.raw)
        if dense is not None and (source.provenance != APPROVED_PROVENANCE or len(dense) != len(index)):
            raise Rejected(422, "invalid-dense-publication")
        rows = [(*row, json.dumps(unit(dense[row[0]], DIMENSIONS)) if dense is not None else None) for row in index]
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
                        # A classification change is a governance action, not new authorship: the content and
                        # its source provenance carry forward unchanged, and the operator's change is recorded by
                        # the new version's predecessor link and the audited authority transition. Only the
                        # curated synthetic marker is not carried, because it certifies curated hosted vectors
                        # that the reclassified version does not have (it remains synthetic, local-only evidence).
                        carried = (Source.provenance if prior["provenance"] == APPROVED_PROVENANCE
                                   else prior["provenance"])
                        source = Source(prior["filename"], prior["title"], authority, prior["scope"],
                                        prior["effective"], prior["expires"], prior["content"], carried,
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
            generation = self.generation(db)
            rows = db.execute("""SELECT d.id document_id,v.id version_id,v.predecessor,v.filename,v.title,
                                 v.authority,v.acl,v.checksum,v.provenance,v.scope,v.effective,v.expires,v.chunk_count
                                 FROM documents d JOIN versions v ON v.id=d.current_version
                                 WHERE d.deleted=0 ORDER BY v.filename,d.id""")
            visible = [dict(r) | {"state": "active"} for r in rows if permits(actor.role, r["authority"], stored_roles(r["acl"]))]
            # A previous version can have had a stricter classification than the current one.
            for row in visible:
                if row["predecessor"]:
                    earlier = db.execute("SELECT authority,acl FROM versions WHERE id=?", (row["predecessor"],)).fetchone()
                    if not earlier or not permits(actor.role, earlier["authority"], stored_roles(earlier["acl"])):
                        row["predecessor"] = None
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
                if permits(actor.role, row["authority"], stored_roles(row["acl"])):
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
            if not row or not isinstance(row["body"], str) or hash_bytes(row["body"].encode()) != row["checksum"]:
                raise Rejected(404, "evidence-unavailable")
            return generation, {field: row[field] for field in ("title", "filename", "authority", "provenance", "body")}

    def _inspect_active(self, db, actor: Principal, document: str):
        if self.identity(db, actor.session_digest) != actor:
            raise Rejected(401, "session-inactive")
        current = db.execute("""SELECT v.id,v.authority,v.acl FROM documents d
                                JOIN versions v ON v.id=d.current_version WHERE d.id=? AND d.deleted=0""",
                             (document,)).fetchone()
        if not current or not permits(actor.role, current["authority"], stored_roles(current["acl"])):
            raise Rejected(404, "evidence-unavailable")
        return self.generation(db), current["id"]

    def _may_open(self, db, actor: Principal, chunk: str) -> bool:
        """Whether the citation or history route would show this actor the exact document version that chunk names."""
        parts = re.fullmatch(rf"({_ID})_({_ID})_([0-9]{{3}})", chunk)
        if not parts:
            return False
        document, version, position = parts.groups()
        return (self._may_inspect(db, actor, document) and self._permitted_version(db, actor, document, version) is not None
                and db.execute("SELECT 1 FROM chunks WHERE version_id=? AND pos=?", (version, int(position))).fetchone() is not None)

    def _may_inspect(self, db, actor: Principal, document: str | None) -> bool:
        try:
            self._inspect_active(db, actor, document)
        except Rejected as refused:
            if refused.status != 404:
                raise
            return False
        return True

    @staticmethod
    def _permitted_version(db, actor: Principal, document: str, version: str | None):
        """That version of that document, if its own classification permits the actor. The document is checked separately."""
        row = db.execute("SELECT id,authority,acl FROM versions WHERE id=? AND doc_id=?", (version, document)).fetchone()
        return row if row and permits(actor.role, row["authority"], stored_roles(row["acl"])) else None

    def _open_details(self, db, actor: Principal, event) -> dict:
        """The document details of one administrative event that the actor may currently see."""
        document = event["document_id"]
        if not self._may_inspect(db, actor, document):
            return {}
        shown = {"document_id": document}
        if version := self._permitted_version(db, actor, document, event["version_id"]):
            shown["version_id"] = version["id"]
            if event["resulting_authority"] == version["authority"]:
                shown["resulting_authority"] = version["authority"]
        previous = db.execute("SELECT predecessor FROM versions WHERE id=? AND doc_id=?", (event["version_id"], document)).fetchone()
        if previous and (earlier := self._permitted_version(db, actor, document, previous["predecessor"])):
            if event["previous_authority"] == earlier["authority"]:
                shown["previous_authority"] = earlier["authority"]
        return shown

    def review_mutations(self, actor: Principal):
        """The latest administrative events. Document details are given only while the reviewer may open that document and version."""
        with self.transaction() as db:
            if self.identity(db, actor.session_digest) != actor:
                raise Rejected(401, "session-inactive")
            if actor.role not in {"admin", "auditor"}:
                raise Rejected(403, "operation-not-permitted")
            events = [dict(row) for row in db.execute("SELECT * FROM mutations ORDER BY seq DESC LIMIT 100")]
            for event in events:
                details = {key: event[key] for key in ("document_id", "version_id", "previous_authority", "resulting_authority")}
                event["restricted_details"] = False
                if any(value is not None for value in details.values()):
                    shown = dict.fromkeys(details) | self._open_details(db, actor, event)
                    event.update(shown, restricted_details=shown != details)
            return self.generation(db), {"events": events}

    def record_decision(self, actor: Principal, generation: int, record: dict, *, event: str = "decided") -> None:
        """Commit one governance decision durably. When this raises, the decision must not be released.

        A decision is recorded only while the actor and generation it was made for are current. The caller checks
        both again under release_lock, because they can change after this commit.
        """
        with self.transaction(write=True) as db:
            if event == "decided":
                self._check_current(db, actor, generation)
            seq = db.execute(
                """INSERT INTO decisions(query_id,event,at,actor,role,policy_version,configuration_version,generation,
                   decision,reason_code,evidence) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (record["query_id"], event, time.time(), actor.subject, actor.role, record["policy_version"],
                 record["configuration_version"], generation, record["decision"], record["reason_code"],
                 json.dumps(record["evidence"]))).lastrowid
            db.execute("DELETE FROM decisions WHERE seq<=?", (seq - MAX_DECISIONS,))

    def review_decisions(self, actor: Principal):
        """The latest decision records, naming only evidence that the reviewer may open. The rest is counted."""
        with self.transaction() as db:
            if self.identity(db, actor.session_digest) != actor:
                raise Rejected(401, "session-inactive")
            if actor.role not in {"admin", "auditor"}:
                raise Rejected(403, "operation-not-permitted")
            rows = [dict(row) for row in db.execute("SELECT * FROM decisions ORDER BY seq DESC LIMIT 100")]
            allowed = {}

            def visible(chunk):
                if chunk not in allowed:
                    allowed[chunk] = self._may_open(db, actor, chunk)
                return allowed[chunk]

            for row in rows:
                evidence = stored_json(row["evidence"], "decision-record-unreadable")
                if not isinstance(evidence, list) or not all(isinstance(chunk, str) for chunk in evidence):
                    raise Rejected(503, "decision-record-unreadable")
                row["evidence"] = [chunk for chunk in evidence if visible(chunk)]
                row["restricted_evidence"] = len(evidence) - len(row["evidence"])
            first = db.execute("SELECT min(seq) FROM decisions").fetchone()[0]
            return self.generation(db), {"decisions": rows, "limit": MAX_DECISIONS, "removed": first - 1 if first else 0}

    def _check_current(self, db, actor: Principal, generation: int | None) -> None:
        if (self.identity(db, actor.session_digest) != actor
                or generation is not None and self.generation(db) != generation):
            raise Rejected(409, "query-snapshot-invalidated")

    def release_lock(self, actor: Principal, generation: int | None):
        db = self.connect()
        try:
            db.execute("PRAGMA busy_timeout=750")
            db.execute("BEGIN IMMEDIATE")
            self._check_current(db, actor, generation)
            return db
        except BaseException:
            db.close()
            raise
