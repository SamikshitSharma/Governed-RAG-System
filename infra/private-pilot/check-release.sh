#!/bin/sh
# check-release.sh SECONDS -- on the pilot machine, as root. Ends with 0 only when the release really answers: the service is active, exactly its
# three containers are healthy, the page and the health address answer, and a request without a token is refused.
# "systemctl start" does not show that. It also ends with 0 when systemd skips the service because one of its conditions is not met.
# It never changes the release. If the release is not ready in time, it ends with 1 and first writes what is needed to find the cause to a file
# that only root can read. That file holds no token. The newest 20 of these files are kept.
set -u
umask 077
limit=${1:?Supply the time limit in seconds}
case $limit in *[!0-9]*) echo 'The time limit must be a whole number of seconds.' >&2; exit 2 ;; esac
[ "$(id -u)" = 0 ] || { echo 'Run this as root.' >&2; exit 2; }
unit=governed-rag-private-pilot
why=
now() { cut -d. -f1 /proc/uptime; }        # The clock may still be corrected shortly after the first boot.
ask() { timeout -k 5 20 "$@" 2>/dev/null; } # Docker can be down, or accept a question and never answer it.

answers() { # The folder of the TLS certificate if the release is set up for Microsoft sign-in, otherwise empty.
    timeout -k 5 45 python3 -I - "$1" <<'PY' 2>/dev/null
import ssl, sys, urllib.error, urllib.request
folder, handlers = sys.argv[1], [urllib.request.ProxyHandler({})]
if folder:
    handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=folder + "/tls-cert.pem")))
opener, codes = urllib.request.build_opener(*handlers), []
for path in ("/", "/api/health", "/api/session"):
    request = urllib.request.Request(("https" if folder else "http") + "://127.0.0.1:3010" + path)
    if folder:
        request.add_header("Host", "127.0.0.1:3030")  # The address at the operator's end of the tunnel.
    try:
        codes.append(opener.open(request, timeout=12).status)
    except urllib.error.HTTPError as error:
        codes.append(error.code)
    except OSError:
        codes.append("none")
print(*codes)
PY
}

ready() { # 0: ready. 1: not yet. 2: waiting longer does not help.
    state=$(ask systemctl is-active "$unit")
    case $state in
        active) ;;
        activating|reloading) why='the service is still starting'; return 1 ;;
        inactive) why='the service is inactive: it was stopped, or systemd skipped it because a condition is not met'; return 2 ;;
        *) why="the service is ${state:-unknown}"; return 2 ;;
    esac
    names=$(ask docker ps --filter "label=com.docker.compose.project=$unit" --filter health=healthy --format '{{.Label "com.docker.compose.service"}}' | sort | tr '\n' ' ')
    [ "$names" = 'api edge ui ' ] || { why="healthy containers: ${names:-none}"; return 1; }
    folder=$(ask docker inspect --format '{{range .Mounts}}{{if eq .Destination "/run/entra-tls"}}{{.Source}}{{end}}{{end}}' "$unit-edge-1")
    codes=$(answers "$folder")
    [ "$codes" = '200 200 401' ] || { why="page, health and a request without a token gave: ${codes:-nothing}"; return 1; }
}

facts() {
    part() { printf '\n== %s\n' "$1"; shift; timeout -k 5 30 "$@" 2>&1 | tail -n 200 | cut -c1-600; }
    printf 'not ready: %s\nUTC %s\n' "$why" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    part 'load, memory and waiting time of the machine' sh -c 'uptime; free -m; for x in cpu memory io; do echo "$x"; cat /proc/pressure/$x; done; cat /sys/fs/cgroup/cpu.max /sys/fs/cgroup/cpu.stat'
    part 'service' systemctl show "$unit" --property=ActiveState,SubState,Result,ExecMainCode,ExecMainStatus,ConditionResult,ConditionTimestamp,ExecMainStartTimestamp,ExecMainExitTimestamp,NRestarts,UnitFileState
    part 'journal of the service' journalctl --unit "$unit" --no-pager --output short-precise
    part 'journal of Docker' journalctl --unit docker --no-pager --output short-precise
    part 'containers, also stopped ones' docker ps --all --no-trunc --format '{{.Names}} | {{.State}} | {{.Status}} | {{.Image}}'
    part 'events of the last 15 minutes' docker events --since 15m --until 0s --filter "label=com.docker.compose.project=$unit" --format '{{.Time}} {{.Action}} {{index .Actor.Attributes "com.docker.compose.service"}} {{index .Actor.Attributes "exitCode"}}'
    for id in $(ask docker ps --all --quiet --filter "label=com.docker.compose.project=$unit"); do
        part 'state, health and health settings of one container' docker inspect --format '{{.Name}} restarts={{.RestartCount}} state={{json .State}} check={{json .Config.Healthcheck}}' "$id"
        part 'its log' docker logs --timestamps --tail 40 "$id"
    done
    part 'Compose configuration in force' sh -c 'cd /opt/governed-rag && set -a && . /etc/governed-rag/private-pilot.env && set +a && docker compose --project-name governed-rag-private-pilot config'
    part 'state disk' sh -c 'findmnt --mountpoint /srv/governed-state; df -h / /srv/governed-state; stat -c "%a %u %n" /srv/governed-state/live /srv/governed-state/live/*'
}

end=$(($(now) + limit))
while :; do
    ready
    case $? in
        0) echo 'ready: the service is active, three containers are healthy, the page and the health address answer, and a request without a token is refused'; exit 0 ;;
        2) break ;;
    esac
    [ "$(now)" -lt "$end" ] || { why="$why (after waiting $limit s)"; break; }
    sleep 3
done
folder=/var/log/governed-rag
install -d -m 0700 "$folder"
file=$folder/not-ready-$(date -u +%Y%m%dT%H%M%SZ)-$$.txt
# The logs hold no token. If one ever did, this would remove it: a token is a word of exactly 43 characters.
facts | sed -E 's/(^|[^A-Za-z0-9_-])[A-Za-z0-9_-]{43}($|[^A-Za-z0-9_-])/\1MASKED\2/g' > "$file"
# A recovery timer can call this every minute for days: keep the newest 20 files.
ls -1 "$folder"/not-ready-*.txt | sort -r | tail -n +21 | while IFS= read -r old; do rm -f -- "$old"; done
printf '%s\n' "NOT READY: $why. Details: $file" >&2
exit 1
