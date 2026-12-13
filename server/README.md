# The Docker server

Everything the homelab runs is on one small x86 machine (Debian 13, plain
Docker). This folder is what you need to rebuild it, beyond the data, which the
nightly backup holds (`../m920q-backup/`).

The projects' deploy settings and file names still say `NAS` (`NAS_SSH`,
`docker-compose.nas.yml`). There it now means **the deploy server**. The NAS
itself only receives backups.

## Rebuild

1. Install Debian 13 without a desktop, with SSH. Disable sleep in the firmware
   and set it to power on after a power cut.
2. Create the `deploy` user with uid 1002 and primary group `users` (gid 100):
   the restored files are owned by those numbers. Add your key, give it
   passwordless sudo for the duration of the setup, and add it to `docker`.
3. Install Docker Engine and the compose plugin from Docker's apt repository,
   plus `python3 iputils-arping smartmontools unattended-upgrades samba`, then
   `systemctl disable --now nmbd winbind` and `systemctl mask samba-ad-dc`.
4. Reserve the server's address and `SHIM_IP` on the router.
5. Here: `cp deploy.env.example .deploy.env`, fill it in, `./setup.sh`.
6. `../m920q-backup/install.sh`, then on the server
   `sudo m920q-backup restore /var/tmp/restore` and copy `share/Container` and
   the Docker volumes into place. Restore never writes over live data itself.
7. Load or build each image (`./deploy` in each project), start dnsmasq,
   homelab-auth and Traefik, then the rest.
8. Reboot, and check that real requests work. "Up (healthy)" is not enough.

`setup.sh` also installs the container checks for the status page
(`homelab-status.timer`, code from `../status/`): run it again after changing
those. Local AI services are in `../ai/`; run `ai/setup-models.sh` on the server
after starting them.

File share: `setup.sh` writes Samba's config (`files/smb.conf.in`): one share,
`Container` (`/share/Container`), for the `deploy` user, on the LAN interface
only and limited to `SMB_ALLOW`. Set its password once, on the server:
`sudo smbpasswd -a deploy` (separate from the SSH key). From the Mac, Finder,
Cmd-K, `smb://<server>/Container`. Mind live databases: don't copy a running
SQLite file out of it.

`./setup.sh check` shows whether the running server still matches this folder.

## Why the extra pieces exist

| File | Problem it solves |
|---|---|
| `macvlan-shim.*` | The host and its bridge containers cannot reach containers that have their own LAN address. **Add new ones to `CHILD_IPS`.** |
| `91-macvlan-shim-arp.conf` | Without it the shim answers for the host's own address and the host loses its DHCP lease. |
| `device-vlan.*` | The server's interface on the device VLAN (Thread, Matter). Also sets `accept_ra_rt_info_max_plen` to 64 on it: the Thread border router announces the route to the Thread mesh in its router advertisements, the kernel ignores those by default, and without the route the Matter server cannot reach Thread devices. Set in the script, not `sysctl.d`, because the interface does not exist yet when `sysctl.d` is applied. |
| `wait-for-lan.*` | Debian reports the network as up before DHCP answers, so containers started with no DNS. |
| `credits-check` + `.service`/`.timer` | Prepaid AI balances run out silently and the apps then fail. Every 30 minutes it reads OpenRouter's account balance and ElevenLabs' characters left, writes `credits-health.json` for the status page's "AI credits" table, and mails (through the backup alert's mail settings) when OpenRouter is under $5 or ElevenLabs under 20%. Thresholds are constants at the top of the script. ElevenLabs' key needs the "User: Read" permission or the page shows the balance as unreadable. |
| `90-panic-reboot.conf` | A headless machine should reboot itself after a kernel panic. |

## Names and certificates

Apps are reached at `https://<app>.homelab.example.com` (your own domain, one
sub-zone). Traefik holds one wildcard Let's Encrypt certificate for it, requested
with a DNS challenge through the domain's DNS provider, so nothing is opened to
the internet. The API token lives only in `traefik-proxy/.env` on the server.

DNS has one rule: **the router is the only DNS server handed out by DHCP.** The
router forwards just the homelab domain to the dnsmasq container, which answers
every name under it with Traefik's address. Internet lookups never depend on this
server, so it can be down or booting without breaking anyone's browsing; only
the homelab names wait for it. Do not add a public resolver as a second DHCP DNS
server: devices then ask it at random and get "no such name" for the homelab names.

The host itself uses the router for DNS too. After a rebuild, set the router's
forward-domain rule again and check one name from another device.
Details: [../README.md](../README.md) ("Names, DNS and HTTPS").

## Model caches

Downloaded AI models are not backed up; they are fetched again on first use.
