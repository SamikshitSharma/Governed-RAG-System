#!/usr/bin/env bash
# entra-files.sh NEW_FOLDER TENANT_ID APP_ID USER_OBJECT_ID -- run in Git Bash. Makes the five sign-in files for the pilot. Prints no key.
# The app registration gets only client-cert.pem. Both certificates end after 14 days.
set -euo pipefail; umask 077; export MSYS_NO_PATHCONV=1
o=$1; for v in "$2" "$3" "$4"; do grep -qE '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' <<< "$v" || { echo "STOP | not an ID in small letters"; exit 1; }; done
mkdir "$o"; cd "$o"
new() { openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 14 -subj "$2" -addext "$3" -keyout "$1-key.pem" -out "$1-cert.pem" 2>/dev/null; }
new tls /CN=127.0.0.1 "subjectAltName=IP:127.0.0.1"; new client "/CN=governed-rag-pilot" "keyUsage=critical,digitalSignature"
printf '{"tenant_id":"%s","client_id":"%s","bindings":{"%s":"op08-pilot-admin"}}\n' "$2" "$3" "$4" > config.json
echo "files: $(ls | tr '\n' ' ')"; echo "browser pin: $(openssl x509 -in tls-cert.pem -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | openssl base64)"
