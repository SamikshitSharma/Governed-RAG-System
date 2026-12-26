#!/bin/sh
# enable-entra.sh DIRECTORY   switch the installed release to HTTPS and Microsoft sign-in
# enable-entra.sh --off       go back to the plain layout and delete the sign-in material from this machine
# DIRECTORY holds exactly tls-cert.pem, tls-key.pem, client-cert.pem, client-key.pem and config.json. Run as root. Prints no content.
set -eu
umask 077
unit=governed-rag-private-pilot.service env=/etc/governed-rag/private-pilot.env keep=/etc/governed-rag/entra
test "$(id -u)" = 0
test -f "$env"
plain() { sed -i '/^COMPOSE_FILE=/d;/^RAG_ENTRA_TLS_DIR=/d;/^RAG_ENTRA_API_DIR=/d' "$env"; }
if [ "${1:?Give the directory or --off}" = --off ]; then
    plain
    systemctl restart "$unit"
    /bin/sh /opt/governed-rag/check-release.sh 60
    docker network rm governed-rag-private-pilot_identity >/dev/null 2>&1 || true
    rm -rf "$keep"
    echo ENTRA_OFF
    exit 0
fi
from=$(realpath "$1")
test "$(ls -A "$from" | sort | tr '\n' ' ')" = "client-cert.pem client-key.pem config.json tls-cert.pem tls-key.pem "
test ! -e "$keep"
# The proxy (user 101) and the API (user 10001) each see only their own files.
install -d -m 0700 "$keep"
install -d -o 101 -g 101 -m 0500 "$keep/tls"
install -d -o 10001 -g 10001 -m 0500 "$keep/api"
for f in tls-cert.pem tls-key.pem; do install -o 101 -g 101 -m 0400 "$from/$f" "$keep/tls/$f"; done
for f in client-cert.pem client-key.pem config.json; do install -o 10001 -g 10001 -m 0400 "$from/$f" "$keep/api/$f"; done
plain
{ echo "COMPOSE_FILE=compose.yaml:compose.override.yaml:compose.entra.yaml:compose.entra-ipv6.yaml"
  echo "RAG_ENTRA_TLS_DIR=$keep/tls"; echo "RAG_ENTRA_API_DIR=$keep/api"; } >> "$env"
systemctl restart "$unit"
rm -rf "$from"
/bin/sh /opt/governed-rag/check-release.sh 60  # ENTRA_ON means that the release answers over HTTPS, not only that the command ended.
echo ENTRA_ON
