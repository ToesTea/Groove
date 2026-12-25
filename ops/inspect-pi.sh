#!/usr/bin/env bash
# Read-only inventory unless --backup is supplied. No network changes.
set -euo pipefail
if [[ $EUID != 0 ]]; then echo "Run with sudo to inspect Pi-hole and sockets"; exit 1; fi
echo '=== Hardware and OS ==='
if [[ -r /proc/device-tree/model ]]; then tr -d '\0' </proc/device-tree/model; echo; fi
uname -m
getconf LONG_BIT
grep -E '^(PRETTY_NAME|VERSION_CODENAME)=' /etc/os-release
grep -E '^(MemTotal|MemAvailable)' /proc/meminfo
df -h /
python3 --version || true
echo '=== Local audio devices ==='
if command -v arecord >/dev/null; then arecord -l || true; else cat /proc/asound/cards || true; fi
echo '=== DNS and DHCP (local information, keep private) ==='
systemctl is-active pihole-FTL || true
if command -v pihole >/dev/null; then pihole -v || true; pihole status || true; fi
if command -v docker >/dev/null; then
 docker ps -a --format '{{.Names}} {{.Image}} {{.Ports}}' | grep -i pihole || true
fi
ss -lntup | grep -E ':(53|67|547)\s+' || true
if [[ -f /etc/pihole/pihole.toml ]]; then
 pihole-FTL --config dhcp.active || true
fi
if [[ -f /etc/pihole/setupVars.conf ]]; then grep '^DHCP_ACTIVE=' /etc/pihole/setupVars.conf || true; fi
if [[ -f /etc/pihole/dhcp.leases ]]; then echo 'Lease count'; wc -l </etc/pihole/dhcp.leases; fi
if [[ -f /etc/pihole/pihole-FTL.db ]]; then
 python3 - <<'PY'
import sqlite3
try:
 db=sqlite3.connect('file:/etc/pihole/pihole-FTL.db?mode=ro',uri=True)
 print('Queries in last 24 h, distinct client count:',db.execute("select count(*), count(distinct client) from queries where timestamp > strftime('%s','now')-86400").fetchone())
except sqlite3.Error:
 print('Query counts unavailable')
PY
fi
echo 'Check router, IPv6, and client DNS/DHCP settings. Listening sockets alone cannot prove dependency.'
if [[ ${1:-} == --backup ]]; then
 umask 077
 target=$(mktemp -d /root/groove-preflight.XXXXXXXX)
 files=()
 for f in etc/pihole etc/dnsmasq.d etc/dnsmasq.conf etc/dhcpcd.conf etc/network/interfaces etc/NetworkManager/system-connections etc/resolv.conf; do
  if [[ -e /$f ]]; then files+=("$f"); fi
 done
 if (( ${#files[@]} )); then
  tar -C / --exclude='pihole-FTL.db*' --exclude='gravity.db*' -czf "$target/config.tgz" "${files[@]}"
  tar -tzf "$target/config.tgz" >/dev/null
 fi
 if [[ -f /etc/pihole/gravity.db ]]; then
  python3 - "$target" <<'PY'
import sqlite3,sys
with sqlite3.connect('file:/etc/pihole/gravity.db?mode=ro',uri=True) as db, sqlite3.connect(sys.argv[1]+'/gravity.db') as out:
 db.backup(out)
 if out.execute('pragma integrity_check').fetchone()[0]!='ok': raise RuntimeError('Invalid gravity backup')
PY
 fi
 echo "Sensitive host backup in $target. Also export Pi-hole Teleporter and back up container volumes if applicable."
fi
