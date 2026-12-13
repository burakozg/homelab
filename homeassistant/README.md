# Home Assistant

The smart-home hub and the voice assistant's brain. One container,
`home-assistant-1`, on the server at `/share/Container/homeassistant-compose/`
(compose file and a `.env` with `HA_IP` and `HA_MAC`). Its configuration is
`/share/Container/homeassistant/` (mounted at `/config`). The image is pinned by
digest; change the digest to upgrade. It has its own LAN address on the shared
macvlan, with a pinned MAC (see the main README).

## How it reaches everything else

| Needs | Where it lives | How HA connects |
|---|---|---|
| MQTT broker (Zigbee devices) | `mosquitto` ([`zigbee2mqtt/`](../zigbee2mqtt/README.md)) | The server's **shim address**, port 1883, user `ha`. |
| Matter devices, Thread | `matter-server` ([`matter/`](../matter/docker-compose.yml)) | `ws://<shim address>:5580/ws` |
| Speech to text, text to speech, wake word | `wyoming/` ([README](../wyoming/README.md)) | Wyoming integration, one entry per service. |
| The voice satellite | the Raspberry Pi ([`pi-satellite/`](../pi-satellite/README.md)) | Wyoming integration, port 10700 on the Pi. |
| Zigbee/Thread adapter | the SLZB ([`zigbee2mqtt/`](../zigbee2mqtt/README.md#the-adapter-slzb)) | SMLIGHT integration (its web API, not the radio socket). |
| LLM for conversation | Ollama on the Mac | Ollama integration; the model is set on its conversation entry. |

**Why the shim address.** HA is on the macvlan, and a macvlan container cannot
reach its own host's main address. The server has a second address on the same
network (the "shim") for exactly this. Services that HA must reach on the host
(Mosquitto, Matter) are addressed by it. `SHIM_IP` is in `server/.deploy.env`.

## Voice assistant (Assist)

Two pipelines exist; the preferred one is the local-Ollama pipeline (the one the Pi selects):

| Step | Component |
|---|---|
| Wake word | not in HA: the Pi satellite asks the openWakeWord service |
| Speech to text | `faster-whisper` through Wyoming |
| Conversation | Ollama (a local model on the Mac). Local intents are tried first. |
| Text to speech | `piper` through Wyoming |

The Pi's "Assistant" select picks the pipeline per satellite. The other pipeline
("Full local assistant") uses HA's built-in conversation agent.

**Debugging a reply that never comes:** Settings, Voice assistants, the pipeline,
**Debug**, then speak to the Pi. It lists the events of the run and the first one
that failed. Whisper's log shows what it heard, and HA's TTS cache
(`<config>/tts/`) gets a new file for every new spoken reply, so a cache that has
not grown is a sign that replies are not being generated.

## Automations worth knowing

They live in `<config>/automations.yaml` (editable in the UI as well). The file
is only re-read on **Reload automations** (Developer tools, YAML) or a restart.

- **Bathroom Heater Auto-Off**: switches the heater off after 45 minutes, also
  after an HA restart (a 5-minute check), retries three times, and sends a
  notification if it is still on.
- **Zigbee Silence Alert**: a phone notification when none of six plugs has
  reported for 30 minutes. It runs inside HA, so the server's `z2m-watchdog`
  covers the case where HA itself is down.
- **Leak Notification**, door and camera automations, lights, heating schedules,
  and **Voice - pause Spotify while talking** (check it is wanted: the Pi now
  ducks AirPlay itself).

The version of `automations.yaml` before the December 2026 changes is kept as
`automations.yaml.bak-before-zigbee-watchdog` in the config directory.

## Things that bite

- **A restart forgets running timers.** Anything waiting on `for:` (such as the
  heater's 45 minutes) starts over or is lost.
- **Adapter firmware updates** offered by the SMLIGHT integration reboot a
  radio and leave Zigbee2MQTT silent. Read the
  [Zigbee runbook](../zigbee2mqtt/RUNBOOK.md) before pressing Install.
- **`external_url`** is the HTTPS homelab name. Webhooks from outside the LAN (for
  example Netatmo) do not work through it.
- **The config directory is root-owned.** The deploy account cannot write it;
  write through the container (`docker exec -i home-assistant-1 sh -c 'cat > /config/<file>'`).
- **HA's log is quiet by default.** Assist and Wyoming problems usually need
  debug logging for `homeassistant.components.assist_pipeline` and
  `homeassistant.components.wyoming`, or the Debug view.

## Backups

The server's nightly archive covers the config directory (see
[`m920q-backup/`](../m920q-backup/README.md)). Before a risky change, copy the file
you are editing next to itself, as the `.bak-*` files here show.
