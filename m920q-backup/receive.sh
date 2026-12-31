#!/bin/sh
# Runs on the NAS as the forced command of the backup key. That key can do only
# what is listed here: add a new archive, list them, fetch one. It cannot open a
# shell, overwrite an archive, or delete one directly. It also accepts the vault
# database dumps, into the sibling folder ../vault-couchdb, and tells the age
# of the source code copy in ../source, and the Raspberry Pi backups into
# ../rhasspy (the newest PI_KEEP are kept).
#   usage in authorized_keys:  command="/path/receive.sh",restrict ssh-ed25519 ...
set -eu
umask 077
DIR=$(dirname "$0")
KEEP=14   # an archive is pruned only if it is beyond the newest KEEP *and* older than KEEP days

DUMPS=$DIR/../vault-couchdb
PI=$DIR/../rhasspy
PI_KEEP=8
PI_NAME='rhasspy-[0-9]{8}-[0-9]{6}\.tar\.gz'
STAMP='[0-9]{8}T[0-9]{6}Z\.json\.gz'

die() { echo "receive: $*" >&2; exit 1; }
# File size from the inode. Not `wc -c < file`: busybox's wc reads the whole file,
# which for fourteen 6 GB archives took longer than the alert's timeout.
size() { stat -c %s "$1" 2>/dev/null || ls -l "$1" | awk '{print $5}'; }
valid() {
  printf '%s\n' "$1" | grep -qxE 'm920q-[0-9]{8}-[0-9]{6}\.tar\.gz' || die "bad archive name"
}

set -f
# shellcheck disable=SC2086
set -- ${SSH_ORIGINAL_COMMAND:-}
set +f
case "${1:-}" in
  put)
    [ $# -eq 3 ] || die "usage: put NAME SHA256"
    valid "$2"
    [ ! -e "$DIR/$2" ] || die "already exists: $2"
    part="$DIR/.$2.$$.part"
    trap 'rm -f "$part"' EXIT
    cat > "$part"
    got=$(sha256sum < "$part" | awk '{print $1}')
    [ "$got" = "$3" ] || die "checksum mismatch"
    gzip -t "$part" || die "not a valid gzip file"
    mv "$part" "$DIR/$2"
    n=0
    for f in $(cd "$DIR" && ls -1 | grep -xE 'm920q-[0-9]{8}-[0-9]{6}\.tar\.gz' | sort -r); do
      n=$((n + 1))
      [ "$n" -le "$KEEP" ] || find "$DIR/$f" -mtime +"$KEEP" -exec rm -f {} \;
    done
    echo "stored $2"
    ;;
  list)
    cd "$DIR"
    for f in $(ls -1 | grep -xE 'm920q-[0-9]{8}-[0-9]{6}\.tar\.gz' | sort); do
      echo "$f $(size "$f")"
    done
    ;;
  get)
    [ $# -eq 2 ] || die "usage: get NAME"
    valid "$2"
    cat "$DIR/$2"
    ;;
  dump-put)
    [ $# -eq 3 ] || die "usage: dump-put NAME SHA256"
    printf '%s\n' "$2" | grep -qxE "(the_brain|hobby)-$STAMP" || die "bad dump name"
    [ ! -e "$DUMPS/$2" ] || die "already exists: $2"
    part="$DUMPS/.$2.$$.part"
    trap 'rm -f "$part"' EXIT
    cat > "$part"
    got=$(sha256sum < "$part" | awk '{print $1}')
    [ "$got" = "$3" ] || die "checksum mismatch"
    gzip -t "$part" || die "not a valid gzip file"
    chmod 644 "$part"
    mv "$part" "$DUMPS/$2"
    db=${2%%-*}
    n=0
    for f in $(cd "$DUMPS" && ls -1 | grep -xE "$db-$STAMP" | sort -r); do
      n=$((n + 1))
      [ "$n" -le "$KEEP" ] || find "$DUMPS/$f" -mtime +"$KEEP" -exec rm -f {} \;
    done
    echo "stored $2"
    ;;
  dump-list)
    cd "$DUMPS"
    for f in $(ls -1 | grep -xE "(the_brain|hobby)-$STAMP" | sort); do
      echo "$f $(size "$f")"
    done
    ;;
  pi-put)
    [ $# -eq 3 ] || die "usage: pi-put NAME SHA256"
    printf '%s\n' "$2" | grep -qxE "$PI_NAME" || die "bad backup name"
    mkdir -p "$PI"
    [ ! -e "$PI/$2" ] || die "already exists: $2"
    part="$PI/.$2.$$.part"
    trap 'rm -f -- "${part:?}"' EXIT
    cat > "$part"
    got=$(sha256sum < "$part" | awk '{print $1}')
    [ "$got" = "$3" ] || die "checksum mismatch"
    gzip -t "$part" || die "not a valid gzip file"
    mv "$part" "$PI/$2"
    n=0
    for f in $(cd "$PI" && ls -1 | grep -xE "$PI_NAME" | sort -r); do
      n=$((n + 1))
      [ "$n" -le "$PI_KEEP" ] || rm -f -- "${PI:?}/${f:?}" "${PI:?}/${f:?}.sha256"
    done
    echo "stored $2"
    ;;
  pi-list)
    [ -d "$PI" ] || exit 0
    cd "$PI"
    for f in $(ls -1 | grep -xE "$PI_NAME" | sort); do
      echo "$f $(size "$f")"
    done
    ;;
  pi-get)
    [ $# -eq 2 ] || die "usage: pi-get NAME"
    printf '%s\n' "$2" | grep -qxE "$PI_NAME" || die "bad backup name"
    cat "$PI/$2"
    ;;
  source-made)
    # when the Mac last copied the source code here (see source-backup)
    cat "$DIR/../source/MADE"
    ;;
  *) die "command not allowed" ;;
esac
