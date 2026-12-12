#!/usr/bin/env bash
# Install or update the weekly security scan on the server. Run on the Mac; safe to repeat.
set -euo pipefail
cd "$(dirname "$0")"
[ -f .deploy.env ] && . ./.deploy.env
SERVER_SSH="${SERVER_SSH:-deploy@server.local}"
SCAN_NETWORKS="${SCAN_NETWORKS:-192.168.1.0/24}"
SCAN_CODE_DIRS="${SCAN_CODE_DIRS:-/share/Container}"
NMAP_IMAGE="${NMAP_IMAGE:-instrumentisto/nmap:7.98}"
TRIVY_IMAGE="${TRIVY_IMAGE:-aquasec/trivy:0.77.0}"
ALERT_ENV="${ALERT_ENV:-/share/Container/security-digest/.env}"
ALERT_TO="${ALERT_TO:-}"
SMTP_HOST="${SMTP_HOST:-smtp.gmail.com}"
SMTP_PORT="${SMTP_PORT:-587}"
case "$SCAN_NETWORKS" in 192.168.1.0/24) echo "set the values in .deploy.env first" >&2; exit 1 ;; esac
srv() { ssh -o BatchMode=yes "$SERVER_SSH" "$@"; }
push() { srv "sudo -n sh -c 'cat > $2.new && chmod $3 $2.new && mv $2.new $2'" < "$1"; }

echo "== tool images (pulled now, so the first night does not depend on the registry)"
srv "docker pull -q '$NMAP_IMAGE' >/dev/null && docker pull -q '$TRIVY_IMAGE' >/dev/null"
echo "== program, config and timer"
push security-scan /usr/local/sbin/security-scan 755
push security-scan.service /etc/systemd/system/security-scan.service 644
push security-scan.timer /etc/systemd/system/security-scan.timer 644
printf 'NETWORKS="%s"\nCODE_DIRS="%s"\nNMAP_IMAGE=%s\nTRIVY_IMAGE=%s\nALERT_ENV=%s\nALERT_TO=%s\nSMTP_HOST=%s\nSMTP_PORT=%s\n' \
  "$SCAN_NETWORKS" "$SCAN_CODE_DIRS" "$NMAP_IMAGE" "$TRIVY_IMAGE" "$ALERT_ENV" "$ALERT_TO" "$SMTP_HOST" "$SMTP_PORT" \
  | srv "sudo -n sh -c 'cat > /etc/security-scan.conf && chmod 600 /etc/security-scan.conf'"
srv "sudo -n systemctl daemon-reload && sudo -n systemctl enable --now security-scan.timer"
echo "installed. Next run: $(srv 'systemctl list-timers security-scan.timer --no-legend' | awk '{print $1,$2,$3}')"
echo "Run one now (takes a while):  ssh $SERVER_SSH sudo systemctl start security-scan"
