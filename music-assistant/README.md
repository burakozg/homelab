# Music Assistant

Plays Spotify to the house's speakers and gives Home Assistant's voice assistant
"play X in the kitchen". One container on the server, in
[`docker-compose.yml`](docker-compose.yml); state in
`/share/Container/music-assistant/data` (covered by the nightly archive).

## How it fits

```
Spotify (Premium) ─► Music Assistant ─► AirPlay: the Pi ("Rhasspy"), the Apple TV
                          │          └► Google Cast speakers
                          └─ Home Assistant integration ─► Assist voice commands
```

Host networking, like the Matter server: it finds speakers by mDNS and they sit on
the devices VLAN, which the server has an interface in. Port 8095 (UI and API) is
open on the LAN; its own login is the protection, so never expose it to the
internet. Traefik serves the UI at `https://music-assistant.<domain>` behind the
central login, with the backend at `http://<SHIM_IP>:8095` (the host's lanshim
address; the Traefik and Home Assistant containers cannot reach the host's main
address). Both route entries are hand-added in the server's Traefik
`dynamic-config.yml`, like Zigbee2MQTT.

## First-time setup (done in the UI, nothing to store in git)

1. Open the UI and create the admin login.
2. Settings → Providers → add **Spotify** and sign in (Premium is required).
3. Check the players: the Pi appears as "Rhasspy". Settings → Players → set a
   sensible default volume on it.
4. Home Assistant → Settings → Devices & services → add **Music Assistant** with
   the URL `http://<SHIM_IP>:8095`.
5. Voice: expose the Music Assistant players to Assist, then try "play <artist> on
   Rhasspy" or use the Music Assistant voice blueprint for free-form requests.

## Upgrading

The image is pinned by digest. Pull the new tag, check its digest, change the
line and `docker compose up -d` on the server. Back up `data/` first for a major
version.

## Known caveats

- The Pi shares its speaker between voice replies and AirPlay
  ([`pi-satellite/`](../pi-satellite/README.md)). Music Assistant uses the AirPlay
  path, so the "AirPlay Duck" lowering while the assistant talks still applies.
  Not yet confirmed with Music Assistant as the source.
- Do not re-enable spotifyd on the Pi (upstream audio-key error).
