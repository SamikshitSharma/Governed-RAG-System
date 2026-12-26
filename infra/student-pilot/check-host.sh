#!/bin/sh
# check-host.sh LABEL -- whole-machine state inside the guest, as root: services, isolation, ports, memory of everything (not only containers).
label=${1:-now}; P=governed-rag-private-pilot; fail=0; E=/etc/governed-rag
ok() { if [ "$2" = 0 ]; then echo "pass | $label: $1 | $3"; else echo "FAIL | $label: $1 | $3"; fail=$((fail+1)); fi; }
if grep -q '^COMPOSE_FILE=' $E/private-pilot.env; then layout="sign-in, HTTPS"; code() { curl -s -m 15 -o /dev/null -w '%{http_code}' --cacert $E/entra/tls/tls-cert.pem -H 'Host: 127.0.0.1:3030' "https://127.0.0.1:3010$1"; }
else layout=plain; code() { curl -s -m 15 -o /dev/null -w '%{http_code}' "http://127.0.0.1:3010$1"; }; fi
systemctl is-active --quiet $P; ok "the service is active" $? "$(systemctl is-active $P), layout: $layout"
c=$(docker ps --format '{{.Names}}={{.Status}}' --filter label=com.docker.compose.project=$P | sort | tr '\n' ' '); n=$(docker ps -q --filter health=healthy --filter label=com.docker.compose.project=$P | wc -l)
[ "$n" = 3 ]; ok "all three containers are healthy" $? "$c"
v=$(docker version --format '{{.Server.Version}}'); [ "${v%%.*}" -ge 28 ]; ok "Docker is 28 or later" $? "$v"
a=$(code /); b=$(code /api/health); d=$(code /api/decision-audit); [ "$a$b$d" = 200200401 ]; ok "page, health and refusal without a token" $? "$a $b $d"
l=$(ss -Hltn | awk '{print $4}' | sort | tr '\n' ' '); echo "$l" | grep -q '127.0.0.1:3010' && ! echo "$l" | grep -qE '(0\.0\.0\.0|\*|\[::\]):(3010|8080|3000|8000)'; ok "the application listens on loopback only" $? "$l"
i=$(docker network inspect -f '{{.Internal}}' ${P}_back); w=$(docker inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}' $P-ui-1); [ "$i" = true ] && [ "$w" = "${P}_back " ]; ok "the interface is only on the inner network, which has no way out" $? "internal=$i ui on: $w"
f=$(findmnt -rno FSTYPE,OPTIONS -M /srv/governed-state); echo "$f" | grep -q '^ext4 .*nosuid,nodev,noexec'; ok "the state is a separate ext4 mount without programs or devices" $? "$f"
s=$(stat -c %a:%u /srv/governed-state/live); [ "$s" = 700:10001 ]; ok "only the API account can read the state" $? "$s"
r=$(iptables -S DOCKER-USER | sed -n 2p); m=$(iptables -S GRAG-METADATA 2>/dev/null | grep -c REJECT); [ "$r" = "-A DOCKER-USER -j GRAG-METADATA" ] && [ "$m" = 2 ]; ok "containers are cut off from the Azure metadata addresses" $? "first rule: $r; refusals: $m"
o=$(journalctl -k -b --no-pager | grep -ciE 'out of memory|oom-kill'); [ "$o" = 0 ]; ok "the kernel stopped nothing for lack of memory" $? "$o events in this boot"
echo "memory | $(free -m | awk '/^Mem/{printf "total %s used %s available %s MiB", $2,$3,$7} /^Swap/{printf "; swap used %s of %s MiB", $3,$2}')"
echo "memory by part | containers $(cat /sys/fs/cgroup/system.slice/docker-*.scope/memory.current 2>/dev/null | awk '{s+=$1} END{printf "%d", s/1048576}') MiB with their file cache; dockerd $(ps -C dockerd -o rss= | awk '{printf "%d",$1/1024}') MiB; containerd $(ps -C containerd -o rss= | awk '{printf "%d",$1/1024}') MiB; shims $(ps -C containerd-shim-runc-v2 -o rss= | awk '{s+=$1} END{printf "%d",s/1024}') MiB"
echo "paging since start | in $(awk '/^pswpin/{print $2}' /proc/vmstat) out $(awk '/^pswpout/{print $2}' /proc/vmstat) pages; disk $(df -h / | awk 'NR==2{print $3" of "$2}') used; up $(cut -d' ' -f1 /proc/uptime) s"
echo "HOST_CHECK_COMPLETE label=$label failed=$fail"; exit $((fail>0))
