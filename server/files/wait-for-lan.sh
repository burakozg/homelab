#!/bin/sh
# Docker copies the host's DNS settings into containers when they start. Debian's
# ifupdown reports "network online" before DHCP has answered, so wait here for a
# default route and a nameserver. Gives up after 120s so Docker still starts.
i=0
while [ $i -lt 120 ]; do
  [ -n "$(ip -4 route show default)" ] && grep -q '^nameserver' /etc/resolv.conf && exit 0
  sleep 1; i=$((i+1))
done
echo "wait-for-lan: no network after 120s, starting Docker anyway" >&2
