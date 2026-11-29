#!/usr/bin/env bash
# Install or update the daily source code copy (Mac -> NAS). Safe to repeat.
# The age check on the server comes with ./install.sh.
set -euo pipefail
cd "$(dirname "$0")"
[ -f .deploy.env ] && . ./.deploy.env
NAS_SSH="${NAS_SSH:-deploy@nas.local}"
NAS_SSH_PORT="${NAS_SSH_PORT:-22}"
NAS_BACKUP_DIR="${NAS_BACKUP_DIR:-/share/CACHEDEV3_DATA/example/homelab-backups/m920q}"
SOURCE_PROJECTS_DIR="${SOURCE_PROJECTS_DIR:-$(cd ../.. && pwd)}"
SOURCE_SKIP="${SOURCE_SKIP:-}"     # space-separated repository folders to leave out
SOURCE_EXTRA="${SOURCE_EXTRA:-}"   # space-separated non-git paths to include
SOURCE_HOUR="${SOURCE_HOUR:-12}"
case "$NAS_BACKUP_DIR" in */example/*) echo "set the values in .deploy.env first" >&2; exit 1 ;; esac

LABEL=local.homelab.source-backup
APP="$HOME/.local/lib/homelab-source-backup"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/source-backup.log"
mkdir -p "$APP" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
# A copy, so the job does not depend on which branch is checked out.
install -m 755 source-backup "$APP/source-backup"

/usr/bin/python3 - "$APP/config.json" "$SOURCE_PROJECTS_DIR" "$NAS_SSH" "$NAS_SSH_PORT" \
  "$(dirname "$NAS_BACKUP_DIR")/source" "$SOURCE_SKIP" "$SOURCE_EXTRA" <<'PY'
import json, sys
path, projects, ssh, port, target, skip, extra = sys.argv[1:]
json.dump({"projects": projects, "ssh": ssh, "port": int(port), "target": target,
           "skip": skip.split(), "extra": extra.split()}, open(path, "w"), indent=2)
PY

# RunAtLoad covers a Mac that was switched off at the scheduled hour; a run
# missed while asleep happens on wake.
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>$APP/source-backup</string>
    <string>$APP/config.json</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>$SOURCE_HOUR</integer><key>Minute</key><integer>0</integer></dict>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF
plutil -lint -s "$PLIST"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed: daily at $SOURCE_HOUR:00, and now. Log: $LOG"
