#!/bin/sh
# Linux does not let a host (or its bridge containers) talk to macvlan containers
# on its own network card. This second macvlan interface is the way round that:
# traffic to those container addresses leaves through it.
#
# Addresses come from /etc/macvlan-shim.conf:
#   PARENT=eth0                       the LAN interface
#   SHIM_IP=192.0.2.9                 a free LAN address, reserved on the router
#   CHILD_IPS="192.0.2.10 192.0.2.11" every container with its own LAN address
set -e
. /etc/macvlan-shim.conf
/usr/local/sbin/wait-for-lan.sh
sysctl -q -p /etc/sysctl.d/91-macvlan-shim-arp.conf
ip link show lanshim >/dev/null 2>&1 || ip link add lanshim link "$PARENT" type macvlan mode bridge
ip addr replace "$SHIM_IP/32" dev lanshim
ip link set lanshim up
for ip in $CHILD_IPS; do
  ip route replace "$ip/32" dev lanshim src "$SHIM_IP"
done
