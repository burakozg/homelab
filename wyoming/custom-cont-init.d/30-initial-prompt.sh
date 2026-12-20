#!/bin/sh
# Give Whisper a default hint from WHISPER_PROMPT (song names, "Marshall",
# "Rhasspy", the command words). It biases spelling and word choice toward
# those; wyoming-faster-whisper only accepts it as a command-line flag.
/lsiopy/bin/python - <<'PYEOF'
p = "/lsiopy/lib/python3.12/site-packages/wyoming_faster_whisper/faster_whisper_handler.py"
s = open(p).read()
if "WHISPER_PROMPT" in s:
    print("initial-prompt: already patched")
    raise SystemExit
old = "            initial_prompt=initial_prompt,\n"
new = "            initial_prompt=initial_prompt or __import__('os').environ.get('WHISPER_PROMPT') or None,\n"
if old not in s:
    print("initial-prompt: line not found, NOT patched")
    raise SystemExit(1)
open(p, "w").write(s.replace(old, new, 1))
print("initial-prompt: patched")
PYEOF
