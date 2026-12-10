#!/usr/bin/env bash
# Report drift between llm_client.py here and the copies vendored into the apps
# (same idea as ../vendor-check.sh, which does this for deploy.lib.sh).
#
#   ./vendor-check.sh          report drift, exit 1 if any
#   ./vendor-check.sh --sync   overwrite every app copy from this one
set -euo pipefail
cd "$(dirname "$0")"
# project : path of the copy inside it
COPIES="security-digest:src vault-ask:vault_ask podcast-digest:podcast_agent intake-digest:intake_digest shortlist:shortlist taster:backend/app"
drift=0
for c in $COPIES; do
  p="${c%%:*}"; dir="${c#*:}"; copy="../../${p}/${dir}/llm_client.py"
  if [ ! -f "$copy" ]; then echo "  ✗ ${p}: MISSING (${dir}/llm_client.py)"; drift=1; continue; fi
  if cmp -s llm_client.py "$copy"; then echo "  ✓ ${p}: in sync"
  elif [ "${1:-}" = "--sync" ]; then cp llm_client.py "$copy"; echo "  ↻ ${p}: updated"
  else echo "  ✗ ${p}: DRIFTED"; drift=1; fi
done
[ "$drift" = 0 ] || { echo; echo "Fix llm_client.py HERE first, then ./vendor-check.sh --sync (each app is its own repo: commit there)."; exit 1; }
