#!/bin/sh
# Run once on the newly provisioned pilot guest, as root, after verifying the SSH host key.
set -eu
umask 077
case "${2:-}" in
    ""|--prepare-only) ;;
    *) printf '%s\n' 'Unexpected bootstrap mode.' >&2; exit 2 ;;
esac
test "$#" -le 2
staging=$(realpath "${1:?Supply the authenticated handoff directory}")
test "$(id -u)" = 0
cd "$staging"
sha256sum --check SHA256SUMS
# Only the seed command's output goes into service, never a backup: the copy below would leave its manifest behind.
test ! -e pilot-seed/backup-sha256.json

disk=$(readlink -e /dev/disk/azure/scsi1/lun0)
test -b "$disk"
test "$(lsblk --bytes --nodeps --noheadings --output SIZE "$disk" | tr -d ' ')" = 34359738368
test "$(lsblk --noheadings --raw --output TYPE "$disk")" = disk
test -z "$(lsblk --noheadings --raw --output MOUNTPOINTS "$disk")"
test -z "$(wipefs --noheadings "$disk")"
test ! -e /etc/governed-rag/private-pilot.env
if findmnt --mountpoint /srv/governed-state >/dev/null; then exit 1; fi

export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=1 -o Acquire::http::Timeout=20 -o Acquire::https::Timeout=20 update
apt-get -y -o DPkg::Lock::Timeout=120 --no-install-recommends install docker.io docker-compose-v2 openssl
systemctl start docker
docker compose version
for image in api.tar ui.tar edge.tar; do
    docker load --input "$image"
done

mkfs.ext4 "$disk"
uuid=$(blkid -s UUID -o value "$disk")
test -n "$uuid"
install -d -m 0700 /srv/governed-state
printf 'UUID=%s /srv/governed-state ext4 defaults,nodev,nosuid,noexec 0 2\n' "$uuid" >> /etc/fstab
mount /srv/governed-state
install -d -o 10001 -g 10001 -m 0700 /srv/governed-state/live
for file in catalog-v1.sqlite provider-ledger.sqlite release-state.json research-summary.json; do
    install -o 10001 -g 10001 -m 0600 "pilot-seed/$file" "/srv/governed-state/live/$file"
done

install -d -m 0755 /opt/governed-rag
install -m 0644 compose.yaml verify-host.sh backup_archive.py recipient-cert.pem /opt/governed-rag
install -d -m 0700 /etc/governed-rag
install -m 0600 pilot-images.env /etc/governed-rag/private-pilot.env
printf 'RAG_STATE_DIR=/srv/governed-state/live\nRAG_STATE_UUID=%s\n' "$uuid" >> /etc/governed-rag/private-pilot.env
# Match the environment inherited by the same verifier when systemd starts it.
set -a
. /etc/governed-rag/private-pilot.env
set +a
/bin/sh /opt/governed-rag/verify-host.sh

install -d -m 0700 /srv/governed-state/handoff
for role in public manager admin; do
    docker run --rm --network none --pull never --user 0:0 \
        --mount type=bind,source=/srv/governed-state/live,target=/state \
        --mount type=bind,source=/srv/governed-state/handoff,target=/handoff \
        --entrypoint python "$RAG_API_IMAGE" -m secure_release.state issue \
        /state "op08-pilot-$role" "$role" "/handoff/$role.token"
done
install -m 0644 governed-rag-private-pilot.service /etc/systemd/system/
systemctl daemon-reload
if [ "${2:-}" != --prepare-only ]; then
    systemctl enable --now governed-rag-private-pilot
fi
