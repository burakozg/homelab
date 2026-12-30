#!/bin/bash
# Runs ON the NAS (bash 3.2, busybox). Moves planned duplicates aside, or back.
#
#   quarantine.sh move    RUN PLAN LOG [SHARE_ROOT]
#   quarantine.sh restore RUN PLAN LOG [SHARE_ROOT]     (PLAN is ignored)
#
# A duplicate goes to <share>/_dedupe-quarantine/<run>/<same path>, by rename on
# its own volume. Immediately before, it is compared byte for byte with the copy
# that stays. Anything unexpected is skipped, never forced. Safe to run again.
set -u
MODE="$1" RUN="$2" PLAN="$3" LOG="$4" ROOT="${5:-/share}"
Q="_dedupe-quarantine"
ok=0 skipped=0

skip() { skipped=$((skipped + 1)); echo "skip: $1: $2"; }
bad_path() { case "/$1/" in */../*|*/./*|*//*) return 0 ;; esac; case "$1" in */*) return 1 ;; esac; return 0; }
present() { [ -e "$1" ] || [ -L "$1" ]; }
case "$RUN" in ''|*[!0-9-]*) echo "bad run id"; exit 2 ;; esac

move_one() {
  local dup="$1" keep="$2" share rel src ref dst
  if bad_path "$dup" || bad_path "$keep"; then skip "$dup" "unsafe path"; return; fi
  share="${dup%%/*}" rel="${dup#*/}"
  src="$ROOT/$dup" ref="$ROOT/$keep" dst="$ROOT/$share/$Q/$RUN/$rel"
  if [ ! -f "$src" ] || [ -L "$src" ]; then skip "$dup" "no longer there"; return; fi
  if [ ! -f "$ref" ] || [ -L "$ref" ]; then skip "$dup" "the copy to keep is missing"; return; fi
  # Two names for one file: moving it would take the kept copy too.
  if [ "$src" -ef "$ref" ]; then skip "$dup" "same file as the copy to keep"; return; fi
  if present "$dst"; then skip "$dup" "already in quarantine"; return; fi
  if ! cmp -s "$src" "$ref"; then skip "$dup" "contents differ"; return; fi
  if ! mkdir -p "$(dirname "$dst")"; then skip "$dup" "cannot create quarantine folder"; return; fi
  if [ "$(stat -c %d "$src")" != "$(stat -c %d "$(dirname "$dst")")" ]; then skip "$dup" "other volume"; return; fi
  # Logged first: an interrupted run must never leave a moved file unlisted.
  printf '%s\n' "$dup" >> "$LOG" || { echo "cannot write $LOG"; exit 1; }
  if mv -n "$src" "$dst" && [ -f "$dst" ] && [ ! -e "$src" ]; then ok=$((ok + 1)); else skip "$dup" "move failed"; fi
}

restore_one() {
  local dup="$1" share rel src dst
  if bad_path "$dup"; then skip "$dup" "unsafe path"; return; fi
  share="${dup%%/*}" rel="${dup#*/}"
  src="$ROOT/$share/$Q/$RUN/$rel" dst="$ROOT/$dup"
  if [ ! -f "$src" ]; then skip "$dup" "not in quarantine"; return; fi
  if present "$dst"; then skip "$dup" "something is already at the original place"; return; fi
  mkdir -p "$(dirname "$dst")"
  if mv -n "$src" "$dst" && [ -f "$dst" ] && [ ! -e "$src" ]; then ok=$((ok + 1)); else skip "$dup" "move failed"; fi
}

case "$MODE" in
  move)
    [ -f "$PLAN" ] || { echo "no plan: $PLAN"; exit 1; }
    while IFS=$'\t' read -r dup keep _; do move_one "$dup" "$keep"; done < "$PLAN"
    echo "moved: $ok, skipped: $skipped" ;;
  restore)
    [ -f "$LOG" ] || { echo "nothing was moved in run $RUN"; exit 1; }
    while IFS= read -r dup; do restore_one "$dup"; done < "$LOG"
    echo "restored: $ok, skipped: $skipped" ;;
  *) echo "unknown mode"; exit 2 ;;
esac
