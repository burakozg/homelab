#!/usr/bin/env bash
# Install or update the server -> NAS backup. Run on the Mac; safe to repeat.
set -euo pipefail
cd "$(dirname "$0")"
[ -f .deploy.env ] && . ./.deploy.env
SERVER_SSH="${SERVER_SSH:-deploy@server.local}"
NAS_SSH="${NAS_SSH:-deploy@nas.local}"
NAS_SSH_PORT="${NAS_SSH_PORT:-22}"
NAS_BACKUP_DIR="${NAS_BACKUP_DIR:-/share/CACHEDEV3_DATA/example/homelab-backups/m920q}"
# Mail settings for backup-alert. ALERT_ENV is a file on the server holding
# SMTP_USER and SMTP_PASSWORD; an empty ALERT_TO means its DIGEST_EMAIL_TO.
ALERT_ENV="${ALERT_ENV:-/share/Container/security-digest/.env}"
ALERT_TO="${ALERT_TO:-}"
SMTP_HOST="${SMTP_HOST:-smtp.gmail.com}"
SMTP_PORT="${SMTP_PORT:-587}"
case "$NAS_BACKUP_DIR" in */example/*) echo "set the values in .deploy.env first" >&2; exit 1 ;; esac
nas() { ssh -p "$NAS_SSH_PORT" -o BatchMode=yes "$NAS_SSH" "$@"; }
srv() { ssh -o BatchMode=yes "$SERVER_SSH" "$@"; }
KEY=/root/.ssh/nas_backup

echo "== receiver on the NAS"
nas "mkdir -p '$NAS_BACKUP_DIR' && chmod 700 '$NAS_BACKUP_DIR' && cat > '$NAS_BACKUP_DIR/receive.sh.new' && chmod 700 '$NAS_BACKUP_DIR/receive.sh.new' && mv '$NAS_BACKUP_DIR/receive.sh.new' '$NAS_BACKUP_DIR/receive.sh'" < receive.sh

echo "== backup key on the server"
srv "sudo -n sh -c 'install -d -m 700 /root/.ssh; [ -f $KEY ] || ssh-keygen -q -t ed25519 -N \"\" -C m920q-backup -f $KEY'"
PUB=$(srv "sudo -n cat $KEY.pub")
# The NAS host key comes from this Mac's known_hosts, which already trusts it.
HOST="${NAS_SSH#*@}"; LOOKUP="$HOST"; [ "$NAS_SSH_PORT" = 22 ] || LOOKUP="[$HOST]:$NAS_SSH_PORT"
HOSTKEYS=$(ssh-keygen -F "$LOOKUP" | grep -v '^#')
printf '%s\n' "$HOSTKEYS" | srv "sudo -n sh -c 'cat > /root/.ssh/known_hosts'"

echo "== authorise the key, restricted to receive.sh"
LINE="command=\"$NAS_BACKUP_DIR/receive.sh\",restrict $PUB"
if ! nas "grep -qF '$(echo "$PUB" | awk '{print $2}')' ~/.ssh/authorized_keys"; then
  printf '%s\n' "$LINE" | nas 'cd ~/.ssh && cp -p authorized_keys authorized_keys.bak-$(date +%Y%m%d-%H%M%S) && { [ -z "$(tail -c1 authorized_keys)" ] || echo >> authorized_keys; } && cat >> authorized_keys'
fi

echo "== program, config and timer on the server"
push() { srv "sudo -n sh -c 'cat > $2.new && chmod $3 $2.new && mv $2.new $2'" < "$1"; }
push m920q-backup /usr/local/sbin/m920q-backup 755
push m920q-backup.service /etc/systemd/system/m920q-backup.service 644
push m920q-backup.timer /etc/systemd/system/m920q-backup.timer 644
printf 'BACKUP_SSH=%s\nBACKUP_PORT=%s\nBACKUP_KEY=%s\nALERT_ENV=%s\nALERT_TO=%s\nSMTP_HOST=%s\nSMTP_PORT=%s\n' \
  "$NAS_SSH" "$NAS_SSH_PORT" "$KEY" "$ALERT_ENV" "$ALERT_TO" "$SMTP_HOST" "$SMTP_PORT" \
  | srv "sudo -n sh -c 'cat > /etc/m920q-backup.conf'"

echo "== vault dump push"
# The jobs container writes dumps here as the deploy user; this sends them on.
srv "sudo -n install -d -m 755 -o \$(id -u) -g \$(id -g) /share/backups/vault-couchdb"
push vault-dump-push /usr/local/sbin/vault-dump-push 755
push vault-dump-push.service /etc/systemd/system/vault-dump-push.service 644
push vault-dump-push.timer /etc/systemd/system/vault-dump-push.timer 644
echo "== alerting"
push backup-alert /usr/local/sbin/backup-alert 755
push backup-alert.service /etc/systemd/system/backup-alert.service 644
push backup-alert.timer /etc/systemd/system/backup-alert.timer 644
srv "sudo -n systemctl daemon-reload && sudo -n systemctl enable --now m920q-backup.timer vault-dump-push.timer backup-alert.timer"
echo "installed. Run one now:  ssh $SERVER_SSH sudo systemctl start m920q-backup"
