#!/bin/sh
# Azure answers every program on a machine at two addresses: 169.254.169.254 (machine data, tokens) and 168.63.129.16 (names on port 53,
# agent data on other ports). Containers get names only. The host keeps both, which its Azure agent needs. Runs before every start of the
# Docker engine, so also before any container starts. If a rule cannot be set, Docker and the release do not start.
set -eu
iptables -N DOCKER-USER 2>/dev/null || iptables -S DOCKER-USER >/dev/null
iptables-restore --noflush <<'RULES'
*filter
:GRAG-METADATA - [0:0]
-A GRAG-METADATA -d 169.254.169.254/32 -j REJECT
-A GRAG-METADATA -d 168.63.129.16/32 -p udp --dport 53 -j RETURN
-A GRAG-METADATA -d 168.63.129.16/32 -p tcp --dport 53 -j RETURN
-A GRAG-METADATA -d 168.63.129.16/32 -j REJECT
COMMIT
RULES
iptables -C DOCKER-USER -j GRAG-METADATA 2>/dev/null || iptables -I DOCKER-USER 1 -j GRAG-METADATA
