#!/bin/sh
# Docker does not try again when a container could not be started at all. This check finds exactly that case and runs the normal start
# command. It also starts the service again when its last start failed. It leaves everything else alone: a stopped service, a container
# that an operator stopped, and a container that Docker is restarting itself. Before each new attempt check-release.sh keeps the facts of the failed one.
set -eu
case $(systemctl is-active governed-rag-private-pilot.service || true) in
  active) ;;
  failed) echo "Starting the service again after it failed"; /bin/sh /opt/governed-rag/check-release.sh 0 || true; systemctl reset-failed governed-rag-private-pilot.service; exec systemctl start governed-rag-private-pilot.service ;;
  *) exit 0 ;;  # Stopped by an operator, or starting at this moment.
esac
ids=$(docker ps --all --quiet --filter label=com.docker.compose.project=governed-rag-private-pilot --filter status=exited --filter status=created)
[ -n "$ids" ] || exit 0
failed=$(docker inspect --format '{{if .State.Error}}{{.Name}}{{end}}' $ids | tr -d '\n')
[ -n "$failed" ] || exit 0
echo "Starting again after a failed start: $failed"
/bin/sh /opt/governed-rag/check-release.sh 0 || true
cd /opt/governed-rag
set -a
. /etc/governed-rag/private-pilot.env
set +a
exec docker compose --project-name governed-rag-private-pilot up --detach --wait --wait-timeout 840
