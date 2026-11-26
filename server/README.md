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
   plus `python3 iputils-arping smartmontools unattended-upgrades`.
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

`./setup.sh check` shows whether the running server still matches this folder.

## Why the extra pieces exist

| File | Problem it solves |
|---|---|
| `macvlan-shim.*` | The host and its bridge containers cannot reach containers that have their own LAN address. **Add new ones to `CHILD_IPS`.** |
| `91-macvlan-shim-arp.conf` | Without it the shim answers for the host's own address and the host loses its DHCP lease. |
| `wait-for-lan.*` | Debian reports the network as up before DHCP answers, so containers started with no DNS. |
| `90-panic-reboot.conf` | A headless machine should reboot itself after a kernel panic. |

The host uses the dnsmasq container for DNS, so give it a second DNS server on
the router (DHCP) for when that container is down.

## Model caches

Downloaded AI models are not backed up; they are fetched again on first use.
