#!/bin/sh
# accept.sh before|after|sign-in -- acceptance test on the machine itself, as root. "before" and "after" belong to the plain layout, with a restart of
# the machine between them. "sign-in" belongs to the layout with Microsoft sign-in, after the way out is closed (-Step Lock).
# It adds one small test document and deletes it again. Receipts without tokens or document text go to /root/acceptance.
set -u
H=$(dirname "$(realpath "$0")") P=governed-rag-private-pilot R=/root/acceptance fail=0
ck() { if [ "$2" = 0 ]; then echo "pass | $1 | ${3:-}"; else echo "FAIL | $1 | ${3:-}"; fail=$((fail+1)); fi; }
work() { w=$1 f=$2; shift 2; python3 "$H/acceptance-workload.py" "$w" --corpus public --credentials /srv/governed-state/handoff --local-rehearsal --receipt "$R/$f.json" "$@" 2>&1 | tail -1; test -f "$R/$f.json" && python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(len(d["checks"]), "checks"); sys.exit(not d["passed"])' "$R/$f.json"; }
back() { s=$(date +%s); while n=$(($(date +%s)-s)); [ $n -lt 900 ]; do [ "$(docker ps -q --filter health=healthy --filter label=com.docker.compose.project=$P 2>/dev/null | wc -l)" = 3 ] && systemctl is-active -q $P && { echo "$n s"; return 0; }; sleep 1; done; echo "not back after 900 s"; return 1; }
reach() { docker exec $P-api-1 python -c "
import socket,sys
def t(x):
    try: socket.create_connection(tuple(x.rsplit('/',1)),6).close(); return 'open'
    except OSError: return 'closed'
print(*map(t,sys.argv[1:]))" "$@"; }
others="169.254.169.254/80 168.63.129.16/80 168.63.129.16/32526 2606:4700:4700::1111/443 1.1.1.1/443"
case ${1:-} in
before)
  mkdir -m 0700 "$R" || exit 1; touch /run/before-restart
  sh "$H/check-host.sh" before; ck "state of the whole machine" $?
  o=$(work exercise exercise); ck "roles, answers, refusals, citations, records, versions, deletion" $? "$o"
  o=$(reach $others); [ "$o" = "closed closed closed closed closed" ]; ck "the API reaches neither the Azure metadata addresses nor the internet" $? "$o"
  for x in "API container" "Docker engine" "containerd"; do
    case $x in API*) kill -KILL "$(docker inspect -f '{{.State.Pid}}' $P-api-1)" ;; Docker*) kill -KILL "$(pidof dockerd)" ;; *) kill -KILL "$(pidof containerd)" ;; esac
    sleep 3; o=$(back); ck "$x killed: back without a command" $? "$o"
  done
  o=$(work recheck recheck-faults --earlier-receipt "$R/exercise.json"); ck "after the faults: the records are still there" $? "$o"
  echo "Next: restart the machine, then run this with 'after'." ;;
after)
  test ! -e /run/before-restart; ck "the machine was really restarted" $?
  o=$(back); ck "after the restart: back without a command" $? "$o"
  sh "$H/check-host.sh" after; ck "after the restart: state of the whole machine" $?
  o=$(work recheck recheck-restart --earlier-receipt "$R/exercise.json"); ck "after the restart: the records are still there" $? "$o" ;;
sign-in)
  sh "$H/check-host.sh" sign-in; ck "state of the whole machine" $?
  o=$(reach login.microsoftonline.com/443); [ "$o" = open ]; ck "the API reaches Microsoft sign-in" $? "$o"
  o=$(docker exec $P-api-1 python -c "
import httpx,time
for _ in range(3):
    t=time.monotonic(); r=httpx.get('https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration',trust_env=False,timeout=httpx.Timeout(5,connect=3)).status_code; s=time.monotonic()-t
    print(r,'in',round(s,2),'s'); assert r==200 and s<3" 2>&1 | tail -3 | tr '\n' ' '); [ "$(echo "$o" | grep -o '200 in' | wc -l)" = 3 ] && ! echo "$o" | grep -q Error; ck "fast enough for the application, which allows 6 s for each request" $? "$o"
  o=$(reach $others); [ "$o" = "closed closed closed closed closed" ]; ck "and neither the Azure metadata addresses nor the rest of the internet" $? "$o" ;;
*) echo "accept.sh before|after|sign-in"; exit 2 ;;
esac
echo "ACCEPTANCE_COMPLETE $1 failed=$fail"; exit $((fail>0))
