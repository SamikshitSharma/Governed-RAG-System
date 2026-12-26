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
if [ -e /etc/governed-rag/private-pilot.env ]; then
    printf '%s\n' 'This guest was set up before. Nothing was changed. To start and check the release: systemctl start governed-rag-private-pilot && sh /opt/governed-rag/check-release.sh 30' >&2
    exit 3
fi
# Any step below can end the script. The last line then names the step, so that a failure is never silent.
step='checking the bundle'
trap 'code=$?; [ "$code" = 0 ] || [ -z "$step" ] || printf "%s\n" "BOOTSTRAP_FAILED while $step (exit $code). Nothing was started. A disk that was already formatted is never formatted again: a new run needs an empty disk." >&2' EXIT
cd "$staging"
sha256sum --check SHA256SUMS
for file in compose.yaml verify-host.sh check-release.sh backup_archive.py recipient-cert.pem pilot-images.env governed-rag-private-pilot.service; do
    test -f "$file"
done
# Only the seed command's output goes into service, never a backup: the copy below would leave its manifest behind.
test ! -e pilot-seed/backup-sha256.json

step='checking the state disk'
disk=$(readlink -e /dev/disk/azure/scsi1/lun0)
test -b "$disk"
test "$(lsblk --bytes --nodeps --noheadings --output SIZE "$disk" | tr -d ' ')" = 34359738368
test "$(lsblk --noheadings --raw --output TYPE "$disk")" = disk
test -z "$(lsblk --noheadings --raw --output MOUNTPOINTS "$disk")"
test -z "$(wipefs --noheadings "$disk")"
if findmnt --mountpoint /srv/governed-state >/dev/null; then exit 1; fi

step='installing Docker'
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=1 -o Acquire::http::Timeout=20 -o Acquire::https::Timeout=20 update
apt-get -y -o DPkg::Lock::Timeout=120 --no-install-recommends install docker.io docker-compose-v2 openssl
systemctl start docker
docker compose version
step='loading the images'
for image in api.tar ui.tar edge.tar; do
    docker load --input "$image"
done

step='preparing the state disk'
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

step='installing and checking the release'
install -d -m 0755 /opt/governed-rag
install -m 0644 compose.yaml verify-host.sh check-release.sh backup_archive.py recipient-cert.pem /opt/governed-rag
install -d -m 0700 /etc/governed-rag
install -m 0600 pilot-images.env /etc/governed-rag/private-pilot.env
printf 'RAG_STATE_DIR=/srv/governed-state/live\nRAG_STATE_UUID=%s\n' "$uuid" >> /etc/governed-rag/private-pilot.env
# Match the environment inherited by the same verifier when systemd starts it.
set -a
. /etc/governed-rag/private-pilot.env
set +a
/bin/sh /opt/governed-rag/verify-host.sh

step='making the access tokens'
install -d -m 0700 /srv/governed-state/handoff
for role in public manager admin; do
    docker run --rm --network none --pull never --user 0:0 \
        --mount type=bind,source=/srv/governed-state/live,target=/state \
        --mount type=bind,source=/srv/governed-state/handoff,target=/handoff \
        --entrypoint python "$RAG_API_IMAGE" -m secure_release.state issue \
        /state "op08-pilot-$role" "$role" "/handoff/$role.token"
done
step='installing the service'
install -m 0644 governed-rag-private-pilot.service /etc/systemd/system/
systemctl daemon-reload
if [ "${2:-}" = --prepare-only ]; then
    printf '%s\n' 'BOOTSTRAP_COMPLETE installed, not started'
    exit 0
fi
# Two commands, because "systemctl enable --now" ends with 0 even when the start failed. Then the release itself is asked, because
# "systemctl start" ends with 0 when systemd skips the service. The service may take 180 seconds; the rest is for a slow Docker start.
systemctl enable governed-rag-private-pilot
step=
started=0
timeout -k 5 240 systemctl start governed-rag-private-pilot || started=$?
ready=0
if [ "$started" = 0 ]; then limit=30; else limit=0; fi
/bin/sh /opt/governed-rag/check-release.sh "$limit" || ready=$?
if [ "$started" != 0 ] || [ "$ready" != 0 ]; then
    printf '%s\n' "BOOTSTRAP_FAILED installed and enabled, but not running: start command $started, check $ready. The state disk is kept. After removing the cause: systemctl start governed-rag-private-pilot && sh /opt/governed-rag/check-release.sh 30" >&2
    exit 1
fi
printf '%s\n' 'BOOTSTRAP_COMPLETE installed, started and answering'
