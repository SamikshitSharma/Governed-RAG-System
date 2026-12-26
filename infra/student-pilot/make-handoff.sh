#!/usr/bin/env bash
# make-handoff.sh FILES SEED OUT TAG -- called by build-handoff.sh. Every file is named here; nothing is collected by a search.
set -euo pipefail
files=$1 seed=$2 out=$3 tag=$4
R="compose.yaml compose.entra.yaml nginx-entra.conf verify-host.sh check-release.sh backup_archive.py acceptance-workload.py governed-rag-private-pilot.service check-host.sh"
G="accept.sh bootstrap.sh compose.override.yaml compose.entra-ipv6.yaml enable-entra.sh free-size.conf governed-rag-recover.service governed-rag-recover.sh governed-rag-recover.timer metadata-guard.sh docker-metadata-guard.conf"
S="catalog-v1.sqlite provider-ledger.sqlite release-state.json research-summary.json"
mkdir "$out" "$out/pilot-seed"
for f in $R $G; do cp "$files/$f" "$out/"; done
for f in $S; do cp "$seed/$f" "$out/pilot-seed/"; done
: > "$out/pilot-images.env"
for s in api ui edge; do
  u=${s^^}; docker save "governed-rag/$s:$tag" -o "$out/$s.tar"
  # The ID differs between Docker's two image stores: the index on the workstation, the configuration on the guest. verify-host.sh accepts exactly these two.
  config=$(tar --force-local -xOf "$out/$s.tar" manifest.json | sed -E 's/.*"Config":"([^"]*)".*/\1/; s#.*/##; s/\.json$//')
  printf 'RAG_%s_IMAGE=governed-rag/%s:%s\nRAG_%s_ID=%s\nRAG_%s_CONFIG_ID=sha256:%s\n' "$u" "$s" "$tag" "$u" "$(docker image inspect -f '{{.Id}}' "governed-rag/$s:$tag")" "$u" "$config" >> "$out/pilot-images.env"
done
cd "$out"; for f in $R $G pilot-images.env api.tar ui.tar edge.tar; do sha256sum --text "$f"; done > SHA256SUMS; for f in $S; do sha256sum --text "pilot-seed/$f"; done >> SHA256SUMS
cat pilot-images.env; echo "files: $(wc -l < SHA256SUMS), $(du -sm . | cut -f1) MiB"
