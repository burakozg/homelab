#!/bin/sh
# Restrict automatic language detection to the languages in WHISPER_LANGS
# (default "en,sv"). Unrestricted, Whisper guessed Turkish and Russian for
# accented Swedish and wrote the sentence in that language. With a limited set it
# still detects per sentence, but picks the likelier of only those languages.
# Needs 10-language-follows-setting.sh (language auto). Patches the file at every
# container start; warns instead of failing if an image update moved the code.
/lsiopy/bin/python - <<'PYEOF'
p = "/lsiopy/lib/python3.12/site-packages/wyoming_faster_whisper/faster_whisper_handler.py"
s = open(p).read()
if "WHISPER_LANGS" in s:
    print("limit-detected-languages: already patched")
    raise SystemExit
old = "        segments, _info = self.model.transcribe(\n"
new = '''        if language is None:
            import os

            allowed = [x.strip() for x in os.environ.get("WHISPER_LANGS", "en,sv").split(",") if x.strip()]
            if allowed:
                audio = faster_whisper.decode_audio(str(wav_path))
                _lang, _prob, probs = self.model.detect_language(
                    audio, vad_filter=self.vad_filter, vad_parameters=self.vad_parameters
                )
                known = {k: v for k, v in probs if k in allowed}
                if known:
                    language = max(known, key=known.get)
        segments, _info = self.model.transcribe(
'''
if old not in s:
    print("limit-detected-languages: line not found, NOT patched")
    raise SystemExit(1)
open(p, "w").write(s.replace(old, new, 1))
print("limit-detected-languages: patched")
PYEOF
