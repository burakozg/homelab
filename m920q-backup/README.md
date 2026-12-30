# m920q-backup

Nightly backup of the Docker server to the NAS.

| | |
|---|---|
| When | 02:30 daily; a missed run happens after the next start; failures retry |
| What | `/share/Container` (data, config, `.env`), Docker volumes, host settings |
| Not included | Docker images, the operating system |
| Databases | SQLite files are snapshotted with the online backup API, apps keep running. A database that stays locked for 10 minutes is skipped with a `WARNING` line and listed again at the end of the run, so one stuck file cannot hold the whole backup (it once held it for nine days). Apps listed in `QUIESCE` (music-assistant, which locks its databases exclusively) are stopped for the few seconds it takes to copy their databases, then started again |
| Where | `NAS_BACKUP_DIR`, on a different volume from the old app folders |
| Kept | the newest 14, and anything younger than 14 days |
| Access | a key restricted to `receive.sh`: add, list, fetch. No shell, no overwrite |

Archives are **not encrypted** and contain API keys. The folder is mode 700.

```sh
cp deploy.env.example .deploy.env   # real values
./install.sh                        # install or update
```

On the server:

```sh
sudo systemctl start m920q-backup          # back up now
sudo journalctl -u m920q-backup -n 50      # what happened
sudo m920q-backup check                    # newest archive and its age
sudo m920q-backup restore /var/tmp/r       # unpack the newest into an empty folder
```

## Restoring one app

1. `sudo m920q-backup restore /var/tmp/r`
2. Stop the app: `docker compose stop` in its folder.
3. Move the live data folder aside (do not delete it), then
   `sudo cp -a /var/tmp/r/share/Container/<app>/data /share/Container/<app>/data`
4. Start it, check it, and remove `/var/tmp/r` (it holds secrets).

A rebuilt server also needs the images: `./deploy` from each app's repo.

## Vault database dumps

The `homelab-jobs` container writes its CouchDB dumps to
`/share/backups/vault-couchdb` on the server. `vault-dump-push.timer` sends new
ones, twice an hour, to the `vault-couchdb` folder beside the archive folder on
the NAS, with the same restricted key. Check what the NAS actually holds with
`sudo vault-dump-push check` — the jobs' own status only sees the local copies.

## Source code copy

`./install-source-backup.sh` (on the Mac) installs a launch agent that runs daily
at 12:00, or on wake, and at login. It writes the `source` folder beside the
archive folder on the NAS: a bundle of every git repository directly under the
projects folder, uncommitted files, and the paths in `SOURCE_EXTRA`. Git-ignored
files and secret-looking files are left out; bundles carry the full history, so
they hold whatever was ever committed. Only the latest copy is kept. Log:
`~/Library/Logs/source-backup.log`. Re-run the installer after changing the
script or settings. Remove with
`launchctl bootout gui/$(id -u)/local.homelab.source-backup` and delete the plist.

## Raspberry Pi backup

With `PI_SSH` set, `install.sh` also adds a weekly backup of the Pi voice
satellite (Sundays 04:30, retried hourly while the Pi is unreachable). The server
fetches a file-level archive and stores it in the `rhasspy` folder beside the
archive folder on the NAS, where the newest 8 are kept. It is not a disk image;
restore steps are inside it (`info/RESTORE.txt`). It is **not encrypted** and
holds the Wi-Fi password, password hashes, SSH keys and Bluetooth pairings.

The server's key for the Pi can only run `pi-backup-stream` (as root), and only
from the server's addresses: the `from=` list in the Pi's `~/.ssh/authorized_keys`
must contain **every address the server can connect from**. The server reaches the
Pi (on the devices VLAN) through its VLAN interface, so the source is that
interface's address, not the main one. When that list was one address short, the
weekly run failed from 2026-12-13 to 2026-12-20 with "Permission denied", and the
Pi's `auth.log` said "correct key but not from a permitted host". If the Pi's
address or host key changes, update `PI_SSH` and run `./install.sh` again; if the
server's interfaces change, update `from=` as well (`ip route get <Pi address>`
shows the source address to allow).

```sh
sudo systemctl start rhasspy-backup            # back up now
sudo rhasspy-backup list                       # what the NAS holds
sudo rhasspy-backup fetch NAME /var/tmp/NAME   # download one
```

## Alerts

`backup-alert.timer` runs at :20 and :50 and checks these: the newest
archive on the NAS (26 h), the newest vault dumps on the NAS (30 h), the source code copy (72 h), the newest Pi
backup (204 h, if configured), and whether the last backup runs succeeded. A problem seen twice in a row is
mailed, repeated daily while it lasts, and followed by a mail on recovery. The
results appear on the status page, which also flags a check that stopped running.

Mail goes through the account in `ALERT_ENV` (by default the security digest's
`.env`, read at send time; nothing is copied). `sudo backup-alert test` sends a
test mail. It cannot report that the server itself is off.

Downloaded AI model caches are left out (see `EXCLUDE` in `m920q-backup`).
