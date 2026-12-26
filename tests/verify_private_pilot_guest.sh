#!/bin/sh
# Run only as root in a disposable Linux container without network. The API image has no shell any more: use the pinned Python 3.11 image of
# secure_release/Dockerfile.api with the Python packages of the API image, and mount the source at /app read-only.
# Mount infra/private-pilot at /pilot read-only and this file at /verify-pilot.sh read-only.
# --start-fails and --start-skipped check that a release that does not run is reported as a failure, although "systemctl enable" and, in the second
# case, also "systemctl start" end with 0.
set -eu
umask 077
case "${1:-}" in
    ""|--prepare-only|--start-fails|--start-skipped) ;;
    *) exit 2 ;;
esac
export PILOT_CONTRACT_MODE="${1:-}"
test -f /.dockerenv
test "$(id -u)" = 0
test ! -e /srv/governed-state
test ! -e /etc/governed-rag/private-pilot.env
export PYTHONPATH=/app
unset RAG_STATE_UUID RAG_STATE_DIR RAG_API_IMAGE RAG_UI_IMAGE RAG_EDGE_IMAGE
unset RAG_API_ID RAG_UI_ID RAG_EDGE_ID RAG_API_CONFIG_ID RAG_UI_CONFIG_ID RAG_EDGE_CONFIG_ID

WORK=$(mktemp -d)
export WORK
mkdir "$WORK/bin" "$WORK/bundle" "$WORK/bundle/pilot-seed" /home/ragoperator
useradd --no-create-home ragoperator
cp /pilot/verify-host.sh /pilot/check-release.sh /pilot/backup_archive.py /pilot/governed-rag-private-pilot.service "$WORK/bundle"
cd "$WORK/bundle"
touch api.tar ui.tar edge.tar compose.yaml
openssl req -x509 -newkey rsa:3072 -nodes -keyout "$WORK/recipient.key" -out recipient-cert.pem \
    -days 1 -subj '/CN=Disposable pilot contract fixture' >/dev/null 2>&1
cat >pilot-images.env <<'ENV'
RAG_API_IMAGE=release-api:fixture
RAG_UI_IMAGE=release-ui:fixture
RAG_EDGE_IMAGE=release-edge:fixture
RAG_API_ID=fixture-api-id
RAG_UI_ID=fixture-ui-id
RAG_EDGE_ID=fixture-edge-id
ENV
GOVERNED_RAG_RELEASE=0 python - <<'PY'
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from enterprise.catalog import Catalog, Source, hash_bytes
from secure_release.state import (
    CATALOG, CORPUS, LEDGER, MARKER, PUBLISHED, RESEARCH, ledger_fingerprint, reset_sessions, sha256,
)

seed = Path("pilot-seed")
catalog = Catalog(seed / CATALOG)
catalog.initialize()
token = catalog.rotate("op08-contract-fixture", "admin")
actor = catalog.authenticate(hash_bytes(token.encode()))
source = Source("fixture.txt", "Synthetic pilot fixture", "public", "fixture", "2026-12-04", None, b"Delay: 8 days")
catalog.mutate(actor, "create", "contract-fixture", source=source)
with closing(catalog.connect()) as db, db:
    db.execute("UPDATE catalog_state SET corpus=?", (CORPUS,))
reset_sessions(seed / CATALOG, "seed", PUBLISHED[CORPUS])  # Stands in for a verified seed.
with closing(sqlite3.connect(seed / LEDGER)) as db, db:
    db.execute("CREATE TABLE calls (id INTEGER PRIMARY KEY, fixture TEXT)")
    db.execute("INSERT INTO calls VALUES (1, 'synthetic accounting watermark')")
(seed / RESEARCH).write_text("{}")
(seed / MARKER).write_text(json.dumps({
    "schema": 1, "operational_profile": "offline-only", "instance_id": "f" * 32,
    "ledger_sha256": ledger_fingerprint(seed / LEDGER), "research_sha256": sha256(seed / RESEARCH),
}))
PY
sha256sum api.tar ui.tar edge.tar compose.yaml verify-host.sh check-release.sh backup_archive.py recipient-cert.pem \
    pilot-images.env governed-rag-private-pilot.service pilot-seed/* >SHA256SUMS

cat >"$WORK/bin/shim" <<'SHIM'
#!/bin/sh
set -eu
case "${0##*/}" in
    readlink) test "$*" = "-e /dev/disk/azure/scsi1/lun0"; printf '%s\n' /dev/fixture-lun ;;
    lsblk)
        case "$*" in
            "--bytes --nodeps --noheadings --output SIZE /dev/fixture-lun") echo 34359738368 ;;
            "--noheadings --raw --output TYPE /dev/fixture-lun") echo disk ;;
            "--noheadings --raw --output MOUNTPOINTS /dev/fixture-lun") : ;;
            *) exit 1 ;;
        esac ;;
    wipefs) test "$*" = "--noheadings /dev/fixture-lun" ;;
    apt-get) test "$DEBIAN_FRONTEND" = noninteractive ;;
    mkfs.ext4) test "$*" = /dev/fixture-lun ;;
    blkid) test "$*" = "-s UUID -o value /dev/fixture-lun"; echo fixture-disk-uuid ;;
    mount) test "$*" = /srv/governed-state; touch "$WORK/mounted" ;;
    findmnt)
        test -f "$WORK/mounted"
        case "$*" in
            "-rn -M /srv/governed-state -o UUID") echo fixture-disk-uuid ;;
            "-rn -M /srv/governed-state -o FSTYPE") echo ext4 ;;
            *) exit 1 ;;
        esac ;;
    systemctl)
        if [ "$*" = "is-active governed-rag-private-pilot" ]; then
            case "$PILOT_CONTRACT_MODE" in --start-fails) echo failed ;; --start-skipped) echo inactive ;; *) echo active ;; esac
            exit 0
        fi
        case "$1" in start|enable|stop|daemon-reload) ;; *) exit 1 ;; esac
        printf '%s\n' "$*" >>"$WORK/service-calls"
        if [ "$PILOT_CONTRACT_MODE $*" = "--start-fails start governed-rag-private-pilot" ]; then exit 1; fi ;;
    docker)
        case "$1" in
            compose) test "$*" = "compose version" ;;
            ps) printf '%s\n' api edge ui ;;  # The healthy services of the release.
            inspect) : ;;                      # The edge has no TLS certificate mounted.
            load) test "$2" = --input; test -f "$3" ;;
            image)
                test "$2 $3 $4" = "inspect --format {{.Id}}"
                case "$5" in
                    release-api:fixture) echo fixture-api-id ;;
                    release-ui:fixture) echo fixture-ui-id ;;
                    release-edge:fixture) echo fixture-edge-id ;;
                    *) exit 1 ;;
                esac ;;
            run)
                test "$1 $2 $3 $4 $5 $6 $7 $8" = "run --rm --network none --pull never --user 0:0"
                shift 8
                test "$1 $2 $3 $4" = "--mount type=bind,source=/srv/governed-state/live,target=/state --mount type=bind,source=/srv/governed-state/handoff,target=/handoff"
                shift 4
                test "$1 $2 $3 $4 $5" = "--entrypoint python release-api:fixture -m secure_release.state"
                shift 5
                test "$2" = /state
                case "$1" in
                    issue)
                        test "$#" = 5
                        exec python -m secure_release.state issue /srv/governed-state/live \
                            "$3" "$4" "/srv/governed-state/handoff/${5##*/}" ;;
                    backup)
                        test "$#" = 3
                        exec python -m secure_release.state backup /srv/governed-state/live \
                            "/srv/governed-state/handoff/${3##*/}" ;;
                    *) exit 1 ;;
                esac ;;
            *) exit 1 ;;
        esac ;;
    *) exit 1 ;;
esac
SHIM
chmod 0700 "$WORK/bin/shim"
for command in readlink lsblk wipefs apt-get mkfs.ext4 blkid mount findmnt systemctl docker; do
    ln -s shim "$WORK/bin/$command"
done
PATH="$WORK/bin:$PATH"
export PATH

# Stands in for the running release: the page and the health address answer, and a request without a token is refused.
python - <<'PY' &
from http.server import BaseHTTPRequestHandler, HTTPServer

class Release(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response({"/": 200, "/api/health": 200, "/api/session": 401}[self.path])
        self.end_headers()

    def log_message(self, *arguments):
        pass

HTTPServer(("127.0.0.1", 3010), Release).serve_forever()
PY

# Isolate the block-device predicate from host disks. Child verifier invocations
# stay real and receive only variables exported by the respective guest scripts.
result=0
(
    test() {
        if [ "$*" = "-b /dev/fixture-lun" ]; then return 0; fi
        command test "$@"
    }
    if [ "$PILOT_CONTRACT_MODE" = --prepare-only ]; then
        set -- "$WORK/bundle" --prepare-only
    else
        set -- "$WORK/bundle"
    fi
    . /pilot/bootstrap-guest.sh
) >"$WORK/bootstrap.log" 2>&1 & wait $! || result=$?
cat "$WORK/bootstrap.log"
last=$(tail -n 1 "$WORK/bootstrap.log")
case "$PILOT_CONTRACT_MODE" in
    --start-*)
        test "$result" = 1
        case "$last" in "BOOTSTRAP_FAILED installed and enabled, but not running:"*) ;; *) exit 1 ;; esac
        if grep -q BOOTSTRAP_COMPLETE "$WORK/bootstrap.log"; then exit 1; fi
        set -- /var/log/governed-rag/not-ready-*.txt
        test "$#" = 1
        test "$(stat -c '%a %u' "$1")" = '600 0'
        printf '%s\n' 'Pilot guest contract passed: a release that does not run is reported as a failure.'
        exit 0 ;;
    --prepare-only) test "$result $last" = '0 BOOTSTRAP_COMPLETE installed, not started' ;;
    *) test "$result $last" = '0 BOOTSTRAP_COMPLETE installed, started and answering' ;;
esac
/bin/sh /pilot/backup-guest.sh
python /pilot/backup_archive.py open /home/ragoperator/pilot-backup.cms "$WORK/recovered" \
    "$WORK/bundle/recipient-cert.pem" "$WORK/recipient.key"

python - <<'PY'
import os
import stat
from pathlib import Path

from enterprise.catalog import Catalog, hash_bytes
from secure_release.state import CATALOG, validate_state

live = Path("/srv/governed-state/live")
recovered = Path(os.environ["WORK"]) / "recovered"
assert validate_state(live) == validate_state(recovered)
for root in (live, recovered):
    catalog = Catalog(root / CATALOG)
    for role in ("public", "manager", "admin"):
        token_file = live.parent / "handoff" / (role + ".token")
        assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
        actor = catalog.authenticate(hash_bytes(token_file.read_bytes()))
        assert actor is not None and actor.subject == f"op08-pilot-{role}" and actor.role == role and not actor.research
expected = ["start docker", "daemon-reload"]
if os.environ["PILOT_CONTRACT_MODE"] != "--prepare-only":
    expected += ["enable governed-rag-private-pilot", "start governed-rag-private-pilot"]
expected.append("stop governed-rag-private-pilot")
assert Path(os.environ["WORK"], "service-calls").read_text().splitlines() == expected
assert stat.S_IMODE(Path("/home/ragoperator/pilot-backup.cms").stat().st_mode) == 0o600
print("Pilot guest contract passed: inherited verifier environment, three production-validated credentials, "
      "verified encrypted recovery and exact accounting watermark.")
PY
