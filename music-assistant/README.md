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

## Gotchas found on first setup

- **Cast speakers fetch their audio**, so Music Assistant must publish a stream
  address they can reach. They sit on the devices VLAN and could not use the
  server's main address: Settings → Core → Stream server → published IP, set to
  the server's devices-VLAN address (`eno1.4`). AirPlay targets are fed instead
  and did not need it.
- **Two different URLs.** Home Assistant's integration wants the full
  `http://<SHIM_IP>:8095`; a bare address there fails with "not a valid url" and
  takes every player entity offline until it is reconfigured. The stream address
  above is a bare IP in Music Assistant's own settings.
- **Restarting Music Assistant used to break Home Assistant.** Music Assistant announces
  itself on the network, and Home Assistant's integration overwrites its saved URL
  from that announcement. The announced address is Music Assistant's `base_url`
  (Settings → Core → Webserver), which defaults to `auto` = the server's main
  address, one Home Assistant cannot reach (it sits on the macvlan). After a restart
  (2026-12-20) the URL became the main address, `media_player.living_room_marshall`
  went unavailable and the assistant's replies had nowhere to play. `base_url` is now
  set to the lanshim address (`http://<SHIM_IP>:8095`), so the announcement carries
  the reachable one and Home Assistant repairs itself. If the players go unavailable
  after a restart, check the integration's URL in Home Assistant first.
- **Voice needs a device and a name to play.** "Play Metallica on <speaker>" works
  (a misspelling still resolves); "play Spotify" or a request with no speaker does
  not, and the language-model fallback then replies that it cannot control music.
- **Say "the song".** "Play X on <speaker>" searches every type and can match an
  artist of that name (it then shuffles that artist's top tracks). "Play the song X
  on <speaker>" searches tracks only and finds the right recording.
- Assist answers "Playing media" when Music Assistant accepts the request, even if
  the speaker then fails; the Music Assistant log is the truth.

## Voice in English and Swedish, no switching

Two sets of sentences live in Home Assistant's `automations.yaml` (not tracked here;
conversation triggers, so one pipeline understands both):

- English: Assist's built-in "play the song X on <speaker>", plus the automation
  **Voice - stop music**.
- Swedish: **Röst - spela musik** ("spela [låten|artisten|spellistan|albumet] X [på]
  marshall|rhasspy", default is a song; "på" is optional) and **Röst - musikkontroll** (stoppa, pausa,
  fortsätt, höj/sänk volymen). The speaker is matched loosely, because speech
  recognition spells "Rhasspy" many ways.

- Heating by voice (English only): **Voice - set thermostat**. "Set the living room
  thermostat to 21", "set dining room temperature to 20.5", "set living room left
  thermostat to 20" and "set all thermostats to 21" all set the same three
  thermostats to the same value: Living Room Left (`netatmo_valve_2`), Living Room
  Right (`netatmo_valve_1`) and Dining Room (`netatmo_valve_3`). Only those room names
  are claimed, so other rooms still use Assist's built-in sentences. Range 5 to 30.
  The `climate.living_room` and `climate.dining_room` entities are disabled, which is
  why Assist's built-in "set temperature" did nothing for those rooms.

- Weather forecast (English only): **Voice - weather forecast**. "What's the weather
  today / tomorrow / this week / this weekend / next week" reads `weather.forecast_home`
  through `weather.get_forecasts`, so it works without the entity being exposed to
  Assist. This week is the next five days; next week is the coming Monday to Sunday as
  far as the forecast reaches. Plain "what's the weather" is Assist's own sentence and
  needs `weather.forecast_home` exposed (Settings → Voice assistants → Expose): weather
  is not in Home Assistant's default exposed domains.

Whisper auto-detects the language per sentence, which only works when a sentence is
one language: keep the speaker names short ("Marshall", "Rhasspy") so a Swedish
sentence has no English words in it. In December 2026 `small-int8` took about
4 s per sentence and `medium-int8` 11 to 12 s on this CPU with no clear gain, so
`small-int8` stays. The Ollama fallback still answers anything that matches no
sentence, and invents what it did.

## Rhasspy is disabled as a target

Since 2026-12-20 the Pi's AirPlay player "Rhasspy" is switched off in Music Assistant
(Settings → Players → Rhasspy → enabled), because its speaker is unplugged and the
assistant's voice goes to the Marshall instead
([`pi-satellite/`](../pi-satellite/README.md)). To use the Pi as a music target
again: plug its speaker back in, set `LOCAL=1` in its `~/cast/config.env` if it
should also speak, and enable the player. While it is disabled, "spela … på
rhasspy" and "stop the music" still name it; the missing player is ignored by the
stop command and makes the Swedish play sentence fail.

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
