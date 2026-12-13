#!/usr/bin/env bash
# The Docker server's own setup, beyond a plain Debian + Docker install. Run on
# the Mac; safe to repeat. It never restarts Docker or reboots.
#   ./setup.sh check    show what differs from this folder (changes nothing)
#   ./setup.sh          install the files, create missing networks
set -euo pipefail
cd "$(dirname "$0")"
[ -f .deploy.env ] && . ./.deploy.env
SERVER_SSH="${SERVER_SSH:-deploy@server.local}"
LAN_PARENT="${LAN_PARENT:-eth0}"
LAN_SUBNET="${LAN_SUBNET:-192.0.2.0/24}"
LAN_GATEWAY="${LAN_GATEWAY:-192.0.2.1}"
LAN_NETWORK="${LAN_NETWORK:-lan}"
INTERNAL_SUBNET="${INTERNAL_SUBNET:-172.20.0.0/22}"
SHIM_IP="${SHIM_IP:-192.0.2.9}"
CHILD_IPS="${CHILD_IPS:-192.0.2.10 192.0.2.11}"
DEVICE_VLAN_ID="${DEVICE_VLAN_ID:-}"       # optional: VLAN id of the Devices network (for Matter)
DEVICE_VLAN_ADDR="${DEVICE_VLAN_ADDR:-}"   # the server's address there, with prefix, e.g. 192.0.2.126/25
SMB_ALLOW="${SMB_ALLOW:-$LAN_SUBNET}"      # who may reach the file share (Samba); the LAN only
case "$SERVER_SSH" in *@server.local) echo "set the values in .deploy.env first" >&2; exit 1 ;; esac
srv() { ssh -o BatchMode=yes "$SERVER_SSH" "$@"; }

CONF=$(mktemp); trap 'rm -f "$CONF"' EXIT
printf 'PARENT=%s\nSHIM_IP=%s\nCHILD_IPS="%s"\n' "$LAN_PARENT" "$SHIM_IP" "$CHILD_IPS" > "$CONF"

SMB=$(mktemp); trap 'rm -f "$CONF" "$SMB"' EXIT
sed -e "s|@IFACE@|$LAN_PARENT|" -e "s|@ALLOW@|127.0.0.1 $SMB_ALLOW|" files/smb.conf.in > "$SMB"

FILES="$CONF:/etc/macvlan-shim.conf:644
$SMB:/etc/samba/smb.conf:644
files/wait-for-lan.sh:/usr/local/sbin/wait-for-lan.sh:755
files/macvlan-shim.sh:/usr/local/sbin/macvlan-shim.sh:755
files/macvlan-shim.service:/etc/systemd/system/macvlan-shim.service:644
files/docker-wait-for-lan.conf:/etc/systemd/system/docker.service.d/wait-for-lan.conf:644
files/90-panic-reboot.conf:/etc/sysctl.d/90-panic-reboot.conf:644
files/91-macvlan-shim-arp.conf:/etc/sysctl.d/91-macvlan-shim-arp.conf:644
files/daemon.json:/etc/docker/daemon.json:644
../status/collect.py:/usr/local/lib/homelab-status/collect.py:644
../status/registry.py:/usr/local/lib/homelab-status/registry.py:644
files/homelab-status.service:/etc/systemd/system/homelab-status.service:644
files/homelab-status.timer:/etc/systemd/system/homelab-status.timer:644
files/credits-check:/usr/local/sbin/credits-check:755
files/credits-check.service:/etc/systemd/system/credits-check.service:644
files/credits-check.timer:/etc/systemd/system/credits-check.timer:644"
if [ -n "$DEVICE_VLAN_ADDR" ]; then
  VCONF=$(mktemp); trap 'rm -f "$CONF" "$SMB" "$VCONF"' EXIT
  printf 'PARENT=%s\nVLAN_ID=%s\nVLAN_ADDR=%s\n' "$LAN_PARENT" "$DEVICE_VLAN_ID" "$DEVICE_VLAN_ADDR" > "$VCONF"
  FILES="$FILES
$VCONF:/etc/device-vlan.conf:644
files/device-vlan.sh:/usr/local/sbin/device-vlan.sh:755
files/device-vlan.service:/etc/systemd/system/device-vlan.service:644"
fi

if [ "${1:-}" = check ]; then
  bad=0
  while IFS=: read -r src dst mode; do
    if srv "sudo -n cat '$dst'" < /dev/null 2>/dev/null | cmp -s - "$src"; then echo "same     $dst"
    else echo "DIFFERS  $dst"; bad=1; fi
  done <<< "$FILES"
  for n in homelab-internal "$LAN_NETWORK"; do
    if srv "docker network inspect '$n' >/dev/null 2>&1" < /dev/null; then echo "present  network $n"
    else echo "MISSING  network $n"; bad=1; fi
  done
  exit $bad
fi

while IFS=: read -r src dst mode; do
  srv "sudo -n sh -c 'mkdir -p \$(dirname $dst) && cat > $dst.new && chmod $mode $dst.new && mv $dst.new $dst'" < "$src"
  echo "installed $dst"
done <<< "$FILES"
srv "docker network inspect homelab-internal >/dev/null 2>&1 || docker network create --subnet '$INTERNAL_SUBNET' homelab-internal"
srv "docker network inspect '$LAN_NETWORK' >/dev/null 2>&1 || docker network create -d macvlan -o parent='$LAN_PARENT' --subnet '$LAN_SUBNET' --gateway '$LAN_GATEWAY' '$LAN_NETWORK'"
srv "sudo -n systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null 2>&1
     sudo -n systemctl daemon-reload && sudo -n sysctl -q --system >/dev/null &&
     sudo -n systemctl enable macvlan-shim.service && sudo -n systemctl enable --now homelab-status.timer credits-check.timer && sudo -n systemctl enable smbd >/dev/null 2>&1 && sudo -n systemctl restart smbd && sudo -n /usr/local/sbin/macvlan-shim.sh
     if [ -n '$DEVICE_VLAN_ADDR' ]; then sudo -n systemctl enable device-vlan.service && sudo -n /usr/local/sbin/device-vlan.sh; fi"
echo "done. Docker settings (daemon.json, boot drop-in) apply at the next Docker restart."
