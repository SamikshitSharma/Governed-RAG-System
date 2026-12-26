#!/bin/sh
# Install the verified release on the free-size guest. Run once as root with the directory that was copied over SSH.
# It differs from infra/private-pilot/bootstrap-guest.sh in five points: the state is a partition of the one disk, packages were
# installed at first boot, the recovery timer is installed, a slow first start gets more time, and containers cannot reach the
# metadata addresses of Azure. The application files are the unchanged files of the approved commit. It ends with 0 only when the release answers.
set -eu
umask 077
staging=$(realpath "${1:?Supply the authenticated handoff directory}")
test "$(id -u)" = 0
cd "$staging"
if [ -e /etc/governed-rag/private-pilot.env ]; then
    printf '%s\n' 'This machine was set up before. Nothing was changed. To start and check the release: systemctl start governed-rag-private-pilot && sh /opt/governed-rag/check-release.sh 60' >&2
    exit 3
fi
# Any step below can end the script. The last line then names the step, so that a failure is never silent.
step='checking the bundle'
trap 'code=$?; [ "$code" = 0 ] || [ -z "$step" ] || printf "%s\n" "BOOTSTRAP_FAILED while $step (exit $code). Nothing was started. A partition that was already formatted is never formatted again." >&2' EXIT
sha256sum --check --strict SHA256SUMS
test ! -e pilot-seed/backup-sha256.json

step='checking the state partition'
part=$(readlink -e /dev/disk/by-partlabel/grag-state)
test -b "$part"
test "$(lsblk --bytes --nodeps --noheadings --output SIZE "$part" | tr -d ' ')" -ge 4294967296
test -z "$(lsblk --noheadings --raw --output MOUNTPOINTS "$part")"
test -z "$(wipefs --noheadings "$part")"
if findmnt --mountpoint /srv/governed-state >/dev/null; then exit 1; fi

step='loading the images'
docker compose version
# The inner network has no address for the host only since Docker 28.
test "$(docker version --format '{{.Server.Version}}' | cut -d. -f1)" -ge 28
for image in api ui edge; do docker load --input "$image.tar"; rm "$image.tar"; done
step='preparing the state partition'
mkfs.ext4 -q "$part"
uuid=$(blkid -s UUID -o value "$part")
test -n "$uuid"
install -d -m 0700 /srv/governed-state
printf 'UUID=%s /srv/governed-state ext4 defaults,nodev,nosuid,noexec 0 2\n' "$uuid" >> /etc/fstab
systemctl daemon-reload
mount /srv/governed-state
install -d -o 10001 -g 10001 -m 0700 /srv/governed-state/live
for file in catalog-v1.sqlite provider-ledger.sqlite release-state.json research-summary.json; do
    install -o 10001 -g 10001 -m 0600 "pilot-seed/$file" "/srv/governed-state/live/$file"
done
step='installing and checking the release'
install -d -m 0755 /opt/governed-rag
install -m 0644 compose.yaml compose.override.yaml compose.entra.yaml compose.entra-ipv6.yaml nginx-entra.conf verify-host.sh check-release.sh backup_archive.py governed-rag-recover.sh metadata-guard.sh enable-entra.sh /opt/governed-rag
if [ -e recipient-cert.pem ]; then install -m 0644 recipient-cert.pem /opt/governed-rag; fi
install -d -m 0700 /etc/governed-rag
install -m 0600 pilot-images.env /etc/governed-rag/private-pilot.env
printf 'RAG_STATE_DIR=/srv/governed-state/live\nRAG_STATE_UUID=%s\n' "$uuid" >> /etc/governed-rag/private-pilot.env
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
        --entrypoint python "$RAG_API_IMAGE" -m secure_release.state issue /state "op08-pilot-$role" "$role" "/handoff/$role.token"
done
step='installing the services'
install -m 0644 governed-rag-private-pilot.service governed-rag-recover.service governed-rag-recover.timer /etc/systemd/system/
install -d -m 0755 /etc/systemd/system/governed-rag-private-pilot.service.d
install -m 0644 free-size.conf /etc/systemd/system/governed-rag-private-pilot.service.d/free-size.conf
install -d -m 0755 /etc/systemd/system/docker.service.d
install -m 0644 docker-metadata-guard.conf /etc/systemd/system/docker.service.d/metadata-guard.conf
/bin/sh /opt/governed-rag/metadata-guard.sh
systemctl daemon-reload
systemctl enable governed-rag-private-pilot.service governed-rag-recover.timer
# The first boot is over, and its network settings stay. Without this line every restart would wait 300 seconds for the Azure metadata address, which -Step Lock closes.
if grep -qs 'dhcp6: true' /etc/netplan/50-cloud-init.yaml; then touch /etc/cloud/cloud-init.disabled; fi
step=
# "systemctl start" also ends with 0 when systemd skips the service, so the release itself is asked. The service may take 900 seconds.
started=0
timeout -k 5 960 systemctl start governed-rag-private-pilot.service || started=$?
ready=0
if [ "$started" = 0 ]; then limit=60; else limit=0; fi
/bin/sh /opt/governed-rag/check-release.sh "$limit" || ready=$?
# The timer that tries a failed start again comes last, so that check-release.sh has kept the facts of this start before anything changes.
timer=0
systemctl start governed-rag-recover.timer || timer=$?
if [ "$started" != 0 ] || [ "$ready" != 0 ] || [ "$timer" != 0 ]; then
    printf '%s\n' "BOOTSTRAP_FAILED installed and enabled, but not running: start command $started, check $ready, recovery timer $timer. The recovery timer starts a failed service again once a minute, but not an inactive one. To look: sh /opt/governed-rag/check-release.sh 60" >&2
    exit 1
fi
printf '%s\n' 'BOOTSTRAP_COMPLETE installed, started and answering'
