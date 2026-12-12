#!/bin/sh
# A foot in the Devices VLAN for the Matter server, which needs the same network
# segment as the devices it controls (mDNS and IPv6 link-local do not cross a
# router). No gateway on it: everything else keeps its normal path.
# Settings come from /etc/device-vlan.conf: PARENT, VLAN_ID, VLAN_ADDR (CIDR).
#
# Only Matter traffic may reach the server on this interface: replies to what the
# server started, ICMP (IPv6 needs it), mDNS and Matter itself. Everything else,
# including ssh, is dropped, so a device on that VLAN cannot walk around the router.
set -eu
. /etc/device-vlan.conf
IF="$PARENT.$VLAN_ID"

ip link show "$IF" >/dev/null 2>&1 || ip link add link "$PARENT" name "$IF" type vlan id "$VLAN_ID"
ip link set "$IF" up
ip -4 addr replace "$VLAN_ADDR" dev "$IF"

# Thread border routers (the SLZB's OTBR) announce the route to the Thread mesh
# as a Route Information Option in their router advertisements. The kernel
# ignores those by default (max_plen 0), and without the route the Matter server
# cannot reach Thread devices. Set here rather than in sysctl.d: this interface
# does not exist yet when sysctl.d is applied at boot.
echo 64 > "/proc/sys/net/ipv6/conf/$IF/accept_ra_rt_info_max_plen"

for T in iptables ip6tables; do
  $T -N DEVICE-VLAN-IN 2>/dev/null || $T -F DEVICE-VLAN-IN
  $T -A DEVICE-VLAN-IN -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
  $T -A DEVICE-VLAN-IN -p udp --dport 5353 -j ACCEPT    # mDNS
  $T -A DEVICE-VLAN-IN -p udp --dport 5540 -j ACCEPT    # Matter
  if [ "$T" = iptables ]; then $T -A DEVICE-VLAN-IN -p icmp -j ACCEPT
  else $T -A DEVICE-VLAN-IN -p ipv6-icmp -j ACCEPT; fi
  $T -A DEVICE-VLAN-IN -j DROP
  $T -C INPUT -i "$IF" -j DEVICE-VLAN-IN 2>/dev/null || $T -I INPUT 1 -i "$IF" -j DEVICE-VLAN-IN
done
