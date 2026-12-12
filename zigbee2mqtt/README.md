# Zigbee2MQTT + Mosquitto

Zigbee for Home Assistant, using a network Zigbee adapter (an SLZB-MR2U whose
CC2652P radio is served as a TCP socket) instead of a USB stick. Lives on the
server at `/share/Container/zigbee2mqtt/`:

```
docker-compose.yml          ships to the server dir
.env                        server only, mode 600 (see deploy.env.example)
mosquitto/config/           mosquitto.conf + passwd (created on the server)
mosquitto/data/             broker persistence
data/                       Z2M's own config, database, network key
```

`configuration.yaml` here is only a **seed**: it is copied to `data/` on first
deploy and Z2M rewrites it afterwards (network key, devices, resolved values).
The adapter address and MQTT password are injected from `.env` through
`ZIGBEE2MQTT_CONFIG_*` environment variables, so no real value is tracked.

## Wiring

- **Mosquitto** publishes 1883 on the server host. Home Assistant sits on the
  macvlan and reaches the host only through the shim address (`SHIM_IP` in
  `server/.deploy.env`), not the server's own address. Two logins in `passwd`:
  `z2m` (Zigbee2MQTT) and `ha` (the HA MQTT integration).
- **Z2M's UI** is routed by Traefik at `zigbee2mqtt.<homelab domain>` behind the
  central login, over `homelab-internal`. Router and service entries live in
  `/share/Container/traefik/dynamic-config.yml`.
- HA: Settings, Devices & services, MQTT, broker = shim address, port 1883,
  user `ha`. Devices then appear through Z2M's `homeassistant: enabled`.

## Radio channel

Zigbee runs on **channel 20**, not Z2M's default 11. The SLZB's other radio is the
Thread border router and Thread also sits on channel 11, a few centimetres away, so
the two interfere. `configuration.yaml` here is a seed, so the value only applies to
a fresh install; on a running one, changing the channel in `data/configuration.yaml`
makes every paired device rejoin or be re-paired, so do it on purpose.

## The adapter's socket whitelist

The SLZB has an **IP whitelist for its sockets** (Security options, up to 3
entries). A client that is not on it is accepted and then dropped within about
0.3 s, before any data. From Z2M this looks like `read ECONNRESET` right after
"Writing CC2530/CC2531 skip bootloader payload", on every radio port, which is
easy to mistake for a wrong adapter type or port. Containers reach the adapter
from the server's address on the adapter's subnet, so **that address must be
whitelisted and must stay fixed** (DHCP reservation). If the server's address
changes, Z2M breaks silently in the same way.

Quick check from the server, independent of Z2M (a Z-Stack ping; a healthy
CC2652P answers `fe02610159...`):

```bash
python3 - <<'PY'
import socket
s = socket.create_connection(("<adapter ip>", 7638), timeout=4)
s.sendall(bytes.fromhex("fe00210120")); s.settimeout(4)
print(s.recv(64).hex() or "EOF")
PY
```

The SLZB-MR2U radios: radio 1 (EFR32MG21) is Thread, radio 2 (CC2652P) is
Zigbee; its generator page shows the per-radio port.

A socket takes one client at a time: do not start a second Z2M, ZHA or the
adapter's own integration against the same radio.

## Deploy

```bash
D=/share/Container/zigbee2mqtt
ssh m920q "mkdir -p $D/mosquitto/config $D/mosquitto/data $D/data"
ssh m920q "cat > $D/docker-compose.yml" < docker-compose.yml
ssh m920q "cat > $D/mosquitto/config/mosquitto.conf" < mosquitto.conf
ssh m920q "[ -f $D/data/configuration.yaml ] || cat > $D/data/configuration.yaml" < configuration.yaml
# create .env from deploy.env.example, then the broker logins:
#   docker run --rm -v $D/mosquitto/config:/c --entrypoint sh eclipse-mosquitto:2 \
#     -c 'touch /c/passwd && mosquitto_passwd -b /c/passwd z2m "$0" && chmod 0700 /c/passwd && chown 1883:1883 /c/passwd' "$MQTT_PASSWORD"
ssh m920q "cd $D && docker compose up -d"
```

Both images are pinned by digest. Add a login later with
`docker exec mosquitto mosquitto_passwd -b /mosquitto/config/passwd <user> <pw>`
then `docker kill -s HUP mosquitto`.
