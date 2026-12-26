#!/usr/bin/env bash
# build-handoff.sh APPROVAL CATALOG NEW_FOLDER -- run in Git Bash from any place. Builds NEW_FOLDER, which is copied to the machine. No network, no Azure.
# APPROVAL is the owner's approval file for this run. It names the commit, its tree, the three images and the source catalog. CATALOG is the catalog that
# "scripts/public-corpus.ps1 -Action Prepare" published. The script stops unless this checkout, the local images and the catalog are exactly those.
# The checkout needs its Python environment in .venv. With RAG_PYTHON another Python with the same packages can be named.
set -euo pipefail
export MSYS_NO_PATHCONV=1 PYTHONDONTWRITEBYTECODE=1
stop() { echo "STOP | $1" >&2; exit 1; }
here=$(cd "$(dirname "$0")" && pwd); approval=$(realpath "$1") catalog=$(realpath "$2") out=$(realpath -m "$3")
cd "$here/../.."; py=${RAG_PYTHON:-.venv/Scripts/python.exe}; w() { cygpath -m "$1" 2>/dev/null || printf '%s\n' "$1"; }
[ ! -e "$out" ] || stop "the output folder exists already"
said=$("$py" -I -c 'import json,re,sys
r=json.load(open(sys.argv[1],encoding="utf-8"))["release"]; v=[r["gitCommit"],r["gitTree"],r["imageTag"],*(r["images"][s] for s in ("api","ui","edge")),r["catalogSha256"]]
ok=all(re.fullmatch(p,x) for p,x in zip(["[0-9a-f]{40}"]*2+["[a-z0-9][a-z0-9.-]{0,60}"]+["[0-9a-f]{64}"]*4,v)); print(*v) if ok else sys.exit("a value has the wrong form")' "$(w "$approval")" | tr -d '\r') || stop "the approval does not name a release"
read -r commit tree tag api ui edge digest <<< "$said"
[ "$(git rev-parse HEAD)" = "$commit" ] && [ "$(git rev-parse 'HEAD^{tree}')" = "$tree" ] || stop "this checkout is not the approved commit"
# next-env.d.ts is written by Next.js itself and is in no image.
changed=$(git status --porcelain --untracked-files=no | grep -vx ' M next-env.d.ts' || true); [ -z "$changed" ] || stop "this checkout has other changes: $changed"
for p in "api=$api" "ui=$ui" "edge=$edge"; do [ "$(docker image inspect -f '{{.Id}}' "governed-rag/${p%%=*}:$tag" 2>/dev/null)" = "sha256:${p#*=}" ] || stop "image ${p%%=*} is not the approved one"; done
[ "$(sha256sum "$catalog" | cut -c1-64)" = "$digest" ] || stop "the catalog is not the approved one"
t=$(mktemp -d "$(dirname "$out")/handoff-tmp.XXXXXX"); trap 'rm -rf "$t"' EXIT
# The files come out of the commit by name, with Unix line ends. Nothing else is copied.
mkdir "$t/files" "$t/source"
for f in secure_release/compose.yaml secure_release/compose.entra.yaml secure_release/nginx-entra.conf \
  infra/private-pilot/{verify-host.sh,check-release.sh,backup_archive.py,acceptance-workload.py,governed-rag-private-pilot.service} \
  infra/student-pilot/check-host.sh infra/student-pilot/guest/{accept.sh,bootstrap.sh,compose.override.yaml,compose.entra-ipv6.yaml,enable-entra.sh,free-size.conf,governed-rag-recover.service,governed-rag-recover.sh,governed-rag-recover.timer,metadata-guard.sh,docker-metadata-guard.conf}
do git show "$commit:$f" > "$t/files/$(basename "$f")"; done
# The pilot is offline-only and calls no model provider, so its provider ledger is a stand-in with one fixture row, as in the guest test.
"$py" -B -c 'import sqlite3,sys; d=sqlite3.connect(sys.argv[1]); d.execute("CREATE TABLE calls (id INTEGER PRIMARY KEY, fixture TEXT)"); d.execute("INSERT INTO calls VALUES (1,?)",("fixture",)); d.commit(); d.close()' "$(w "$t/ledger.sqlite")"
cp "$catalog" "$t/source/catalog.sqlite"
"$py" -B -m secure_release.state seed "$(w "$t/source/catalog.sqlite")" "$(w "$t/ledger.sqlite")" "$(w "$t")" "$(w "$t/seed")"
bash "$here/make-handoff.sh" "$t/files" "$t/seed" "$out" "$tag"
echo "HANDOFF_COMPLETE commit=$commit tree=$tree"
