# Wyoming voice services

Three small containers that give Home Assistant ears and a voice. They live on
the server at `/share/Container/wyoming/` (compose file plus a `.env` holding the
`*_IP` and `*_MAC` values), each with its own address on the shared macvlan and a
pinned MAC. Images are pinned by digest.

| Service | Container | Port | Job | Settings |
|---|---|---|---|---|
| `faster-whisper` | `wyoming-faster-whisper-1` | 10300 | speech to text | model `small-int8`, language auto-detected (English and Swedish) |
| `piper` | `wyoming-piper-1` | 10200 | text to speech | default voice in the compose file; HA's pipelines choose voices per assistant |
| `openwakeword` | `wyoming-openwakeword-1` | 10400 | wake-word detection | the Pi uses `ok_nabu` |

Home Assistant uses `faster-whisper` and `piper` as Wyoming integrations. The Pi
satellite ([`pi-satellite/`](../pi-satellite/README.md)) talks to `openwakeword`
directly and streams audio to HA only after the wake word.

## English and Swedish

`small-int8` is multilingual and `WHISPER_LANG` is `auto`. wyoming-faster-whisper
normally lets the language Home Assistant sends with each request (the pipeline's,
`en`) override that, so auto-detect never ran. `custom-cont-init.d/10-language-follows-setting.sh`
removes that override on every start; its log line says `patched` (or warns if an
image update moved the line). Unrestricted auto-detect guessed Turkish and Russian for accented Swedish (and wrote
the sentence in that language), so `custom-cont-init.d/20-limit-detected-languages.sh`
restricts it to the languages in `WHISPER_LANGS` (`en,sv`): still per sentence, but a
choice between only those. Add a language there if the household needs one.
`custom-cont-init.d/30-initial-prompt.sh` makes `WHISPER_PROMPT` (in the compose file)
the default hint: song titles, "Marshall", "Rhasspy" and the command words. In tests it
turned "pomarshal" into "på Marshall" and "rasby" into "Rhasspy". Add her favourite
titles there (keep it short; a very long prompt slows decoding and can make Whisper
echo it on noise).
Trade-offs: every pipeline now auto-detects, a very
short phrase can be misjudged as another language, and replies are still spoken
in the pipeline's own voice. Measured: `medium-int8` took 11 to 12 s per sentence against 4 s for `small-int8`, so it is not used. To go back, set `WHISPER_LANG: en`, drop the mount
and recreate the container.

## Health and logs

```bash
ssh m920q 'docker ps --format "{{.Names}}\t{{.Status}}" | grep wyoming'
ssh m920q 'docker logs --since 1h wyoming-faster-whisper-1 | tail'   # what it heard
```

Whisper logs each transcript. A single `AssertionError ... _transcriber_future`
traceback now and then appears when a client sends audio at an odd moment; it
has not been linked to a user-visible failure.

## Notes

- **Voices are files.** Downloaded Piper voices live under `./piper` and are
  left out of the backup (they can be fetched again).
- **Do not run a second copy** to test a theory while one is starting; these
  containers load models on start.
- Moving a container to a new address means a new MAC pin and, if it must be
  reachable from the host, an entry in `CHILD_IPS` (see `server/README.md`).
