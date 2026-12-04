#!/bin/sh
# Stop the pilot after its checks and prepare the single off-guest ciphertext handoff.
set -eu
umask 077
test "$(id -u)" = 0
test ! -e /home/ragoperator/pilot-backup.cms
set -a
. /etc/governed-rag/private-pilot.env
set +a
/bin/sh /opt/governed-rag/verify-host.sh
systemctl stop governed-rag-private-pilot

handoff=/srv/governed-state/handoff
test ! -e "$handoff/backup"
test ! -e "$handoff/pilot-backup.cms"
docker run --rm --network none --pull never --user 0:0 \
    --mount "type=bind,source=$RAG_STATE_DIR,target=/state" \
    --mount "type=bind,source=$handoff,target=/handoff" \
    --entrypoint python "$RAG_API_IMAGE" -m secure_release.state backup /state /handoff/backup
python3 /opt/governed-rag/backup_archive.py seal "$handoff/backup" \
    "$handoff/pilot-backup.cms" /opt/governed-rag/recipient-cert.pem
install -o ragoperator -g ragoperator -m 0600 "$handoff/pilot-backup.cms" /home/ragoperator/pilot-backup.cms
sha256sum /home/ragoperator/pilot-backup.cms
