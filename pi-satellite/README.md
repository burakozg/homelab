# Pi voice satellite

A Raspberry Pi 3B+ (Debian 12) with a USB microphone and a USB speaker. It is
Home Assistant's voice satellite and also an AirPlay 2 speaker named "Rhasspy".
(The hostname and user are `rhasspy` for historical reasons: the old Rhasspy
setup was replaced by Wyoming.) Nothing here is deployed from this repo; the Pi
is configured by hand and backed up weekly (below). This note is the rebuild map.

Access: `ssh rhasspy@<pi address>` (use `-o HostKeyAlias=<pi address>` if the
address is not in `known_hosts`). The Pi is on Wi-Fi; its router reservation keeps
the address fixed.

## What runs

| Service | What it does |
|---|---|
| `wyoming-satellite` | The voice satellite, in `~/wyoming-satellite`. Listens on port 10700 for HA. |
| `shairport-sync` + `nqptp` | AirPlay 2 receiver, built from source in `~/src` (the apt package was purged). Runs as user `rhasspy`. |
| `avahi-daemon` | Announces the AirPlay service. Its "not fitting in legacy unicast packet" warnings are harmless. |

`wyoming-satellite` is a systemd unit. Its command line, with placeholders:

```
script/run --name pi-satellite --uri tcp://0.0.0.0:10700
  --mic-command "arecord -D plughw:Device,0 -r 16000 -c 1 -f S16_LE -t raw"
  --snd-command "aplay -D speaker -r 22050 -c 1 -f S16_LE -t raw"
  --wake-uri tcp://<wake word address>:10400 --wake-word-name ok_nabu
  --awake-wav ~/sounds/awake.wav --timer-finished-wav ~/sounds/timer.wav
  --detection-command "~/duck.sh down"
  --tts-played-command "~/duck.sh up" --error-command "~/duck.sh up"
```

## One speaker, several sources

Voice replies and AirPlay share the USB speaker through ALSA:

```
satellite replies ──────────────► speaker (plug) ─► speaker_mix (dmix) ─► USB speaker
AirPlay ─► airplay (softvol "AirPlay Duck") ─► speaker
```

Config is `/etc/asound.conf`. `dmix` needs `RemoveIPC=no` in systemd's logind
settings. **Never point anything at `plughw` directly**: it would take the device
exclusively and block the sharing.

**Ducking.** `~/duck.sh down|up` lowers the "AirPlay Duck" control to about -22 dB
while the assistant listens and replies, and restores it afterwards. A timer
(default 60 s) restores the volume if no "up" ever arrives.

## Why spotifyd is off

It failed with an upstream audio-key error. Spotify is played to the Pi over
AirPlay instead. Do not re-enable `spotifyd`. The Bluetooth speaker setup was
removed at the owner's request.

## When replies do not come

1. **Satellite:** `systemctl status wyoming-satellite` and its journal. A line
   `Waiting for wake word` after each run means the pipeline finished. A crash at
   boot with `Network is unreachable` is the satellite starting before Wi-Fi is up;
   systemd restarts it within a second.
2. **Home Assistant:** the pipeline Debug view (see
   [`homeassistant/`](../homeassistant/README.md)). The Pi plays its own sounds
   even when HA produces no reply, so "it beeps" does not mean the pipeline works.
3. **Power:** `vcgencmd get_throttled`. A non-zero value means under-voltage or
   throttling has happened since boot (`0xd0000` in December 2026). A weak supply
   causes reboots and glitchy audio.
4. **Audio device:** `amixer -c V3 scontents`; the speaker card is named `V3`, the
   microphone `Device`.

## Backup and restore

A weekly file-level archive is fetched by the server (see
[`m920q-backup/`](../m920q-backup/README.md#raspberry-pi-backup)), kept on the NAS
(newest eight), with restore notes inside (`info/RESTORE.txt`). It is not
encrypted and contains the Wi-Fi password, SSH keys and password hashes.
