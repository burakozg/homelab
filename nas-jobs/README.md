# nas-jobs

The homelab's scheduled jobs, run by one small container on the deploy server
("NAS" in the names here is historical)
(`homelab-jobs`) instead of Mac LaunchAgents — so they happen while the laptop is
shut.

| job | when | does |
|---|---|---|
| `backup-the_brain` | 03:30 | `../backup-vault.sh` for the security vault |
| `backup-hobby` | 03:45 | the same for the taster/family-calendar vault |
| `vault-doctor` | 04:00 | `../vault-doctor.py`: fix what is mechanically safe, record the rest in `vault-health.json` |
| `live` | every 30 min | probe the apps, write `live.json`, rebuild the Status page |
| `inky` | 04:30 | prepare the pages for the Inky Frame desk dashboard (`../inky-dashboard`), served by the second container, `inky-dashboard` |

It schedules itself (`scheduler.py`; the NAS it was written for had no cron). It keeps `jobs.json` so a
restart does not repeat a job that ran today, and a restart after a missed slot
catches up immediately. A job still running when its next slot arrives is skipped,
not stacked. First start therefore runs everything once.

## The Inky dashboard's server

The same image also runs as a second container, `inky-dashboard`
(`../inky-dashboard`): the desk e-ink display's pages, served on **host port
8091** (container 8090; `intake-digest` already publishes 8090) behind `INKY_TOKEN`.
It is the only thing here that listens on the LAN. It mounts `/data` read-only
except `/data/inky`, and reads `jobs.env` (for the apps' probe keys) and
`inky.env` (token, Home Assistant URL and token, DNS and gateway addresses),
both rendered by `./deploy` from git-ignored `.deploy.env` files and mode 600.
The nightly `inky` job (04:30) builds the prepared pages and fetches the security
feeds; `./deploy run inky` does it now (about a minute: NVD is rate-limited).

## What runs elsewhere

Container state, built revisions and config drift are checked by
`homelab-status.timer` on the server's host (`../server`), because this container
has **no `docker.sock`** on purpose. Tests, git state and outdated packages stay
on the Mac (`../status.sh`), which sends `source.json` / `slow.json` here
(`./deploy push`).

## Use

```sh
cp deploy.env.example .deploy.env   # real host, NAS_APP_DIR, JOBS_BACKUP_DIR
./deploy             # build, ship, start
./deploy check       # healthy? live.json fresh? newest backup per db?
./deploy run live    # run one job now (also vault-doctor, backup-the_brain, backup-hobby)
./deploy logs
./deploy push        # send the Mac's source and test snapshots (status.sh does this)
```

`./deploy render` writes `deploy-out/` (compose, `targets.json`, and `jobs.env` —
credentials, mode 600, git-ignored). `targets.json` is the app registry resolved
for the server: apps are reached by container name on `homelab-internal`, or by their
LAN address, rather than through Traefik from outside.

## Things that bit

- **Backups leave the machine.** `JOBS_BACKUP_DIR` is on the server's only disk;
  `../m920q-backup` sends each dump to the NAS. Check there, not only here.
- **Memory.** The NAS was tight, so the container is capped at 384 MB. The doctor
  pages through `_all_docs` and the backup verifies by streaming for that reason.
- **Health is the heartbeat file**, refreshed by the scheduler loop; "healthy"
  means the loop is alive, not that every job succeeded — `./deploy check` and the
  Status page cover that.
