# Zigbee runbook: silent network, adapter firmware updates

Operational notes from the December 2026 incidents. Setup and wiring are in
the Zigbee2MQTT README (`zigbee2mqtt/README.md`). Real addresses are on the server, not in this note.

## Summary

Twice in two days (2026-12-12 and 2026-12-13) every Zigbee device went silent for
hours with nothing in any log. Heaters could not be switched off, door and leak
sensors were deaf, and Assist voice commands that touched Zigbee timed out.
The cause was **installing a firmware update for the SLZB adapter from Home
Assistant**. A restart of the `zigbee2mqtt` container fixes it.

## Symptoms

- Z2M container is "Up"; its TCP socket to the adapter is `ESTABLISHED`; the
  adapter answers ping.
- No device has reported for a long time. Z2M logs only its periodic health lines.
- Every command times out: `ZCL command ... failed (--> 'SREQ: AF - dataRequest ...: 0x00: SUCCESS')`.
  The radio accepted the frame, the device never answered.
- `Failed to backup: Error: Cannot backup - adapter not commissioned` in Z2M's log.
- Restarting Z2M logs `Failed to disable join on stop ... adapter not commissioned`
  and then starts with `zigbee-herdsman started (restored)`.

## Cause

HA's SMLIGHT integration manages the adapter and has update entities: **Core
firmware** and one **Zigbee firmware** per radio (the Zigbee radio and the Thread
radio). Installing one flashes the adapter and reboots a radio. Z2M keeps its
socket to a radio that comes back uninitialised, and stays that way until Z2M
reconnects and restores the network from `data/coordinator_backup.json`.

Evidence: Z2M's startup log prints the coordinator firmware revision; it was
`20261209` at 18:14 and `20261212` at 23:12 on 2026-12-13, with the outage at
about 21:31, the time the update was installed.

## Fix

```bash
ssh m920q docker restart zigbee2mqtt
ssh m920q "docker logs --since 2m zigbee2mqtt | grep -c \"MQTT publish: topic 'zigbee2mqtt/[A-Z]\""   # > 0 means devices are talking
```

## Updating the adapter firmware safely

1. Switch off anything that must not be left running (heaters).
2. `ssh m920q docker stop zigbee2mqtt` so Z2M is not attached to the radio.
3. Install the update in HA (SMLIGHT update entities) and wait for the adapter.
4. `ssh m920q docker start zigbee2mqtt`, then check devices are reporting.

Do not probe the adapter's Zigbee port while Z2M runs: the socket takes one client.

## Safety nets

| What | Where | Does |
|---|---|---|
| `z2m-watchdog` | server, root, systemd timer every 5 min | No device message for 20 min: restart Z2M, wait 2 min, mail the result. Max one restart per 3 h; if that does not help, mail once and stop. `z2m-watchdog check` only reports. |
| Zigbee Silence Alert | HA automation | Phone notification when none of six plugs has reported for 30 min. Runs inside HA, so it cannot report HA itself being down. |
| Bathroom Heater Auto-Off | HA automation | Switches off after 45 min on. A 5-minute check also catches a timer lost to an HA restart, retries the off command 3 times, and sends a notification if the heater is still on. |

The two HA automations live in HA's `automations.yaml`; the file before the
change is kept as `automations.yaml.bak-before-zigbee-watchdog` in HA's config
directory. Automations are loaded from that file only after a reload.

The heater has no fallback if the radio is down, so treat it as manual-only
until Zigbee is confirmed working. The plug's own hardware auto-off (if it
supports one) would be a backstop that needs no network.

## Other findings from the same investigation

- **HA's Ollama integration** points at the Mac, not the server, and works
  (about 1 s warm, 24 s cold start).
- **Assist voice replies** (Pi satellite): the Pi hears the wake word, Whisper
  transcribes correctly, the pipeline is Whisper, Ollama, Piper. HA had generated
  no TTS reply since 2026-11-27. Not yet re-tested after Zigbee was restored; the
  Assist debug view (Settings, Voice assistants, pipeline, Debug) shows the step
  that fails.
- **Pi under-voltage:** `get_throttled` reported past under-voltage and
  throttling. A weak power supply is a plausible cause of Pi reboots.

## Open items

- Find out whether the SLZB has auto-update on (its web UI needs a login).
- Re-test Assist voice replies now that Zigbee works.
- Optionally enable the plug's hardware auto-off as a backstop.
