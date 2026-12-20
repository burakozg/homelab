#!/bin/sh
# Make WHISPER_LANG authoritative. wyoming-faster-whisper normally lets the
# language Home Assistant sends with each request (the pipeline's, here "en")
# override its own setting, so WHISPER_LANG=auto never auto-detects. This
# removes that override so one pipeline can hear both English and Swedish.
# Runs at every container start (linuxserver custom-cont-init.d); a no-op when
# already patched or when an image update changed the line (then it only warns).
f=/lsiopy/lib/python3.12/site-packages/wyoming_faster_whisper/dispatch_handler.py
old='transcribe.language or self._loader.preferred_language'
new='self._loader.preferred_language'
if grep -qF "$old" "$f"; then
  sed -i "s/$old/$new/" "$f" && echo "language-follows-setting: patched"
else
  echo "language-follows-setting: line not found, language override NOT removed" >&2
fi
