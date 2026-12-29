# inky-dashboard

The Inky Frame 7.3" on the desk as a homelab dashboard. Same power scheme as the
family calendar it replaced: the board is off between wakes, and each wake is a
WiFi connect plus one e-ink refresh, which is the whole battery budget. So it
**never cycles on its own**.

| wake | shows |
|---|---|
| 05:00 RTC alarm (after the 04:30 build) | **Home**: services, backups, AI credits, code drift, tests |
| **A** | Home Assistant: unavailable entities, low batteries (worked out on press) |
| **B** | Servers and network: every app's verdict, DNS, gateway, certificate (on press) |
| **C** | Backups: every check, re-read on press |
| **D** | Code drift per repo, AI credit detail and trend (prepared at night) |
| **E** | Outlook: outdated packages, tests, security digest (prepared at night) |

Pressing the button of the page that is open goes back to Home.

## Pieces

```
build.py    snapshot -> page JSON (pure functions; what goes where)
live.py     the pages worked out on a press (Home Assistant, servers, network)
server.py   HTTP on :8090 in the container, published as :8091 (token), and `--build` for the nightly job
frame/      MicroPython for the Pico: main.py, draw.py, net.py (+ helpers from the calendar)
preview.py  render a page JSON to a PNG with the frame's own draw.py (layout check)
```

The server decides the content *and* the rectangles; the frame paints them. A
page is JSON (shape in `build.py`'s docstring). No data is invented: missing
data colours a tile amber ("not checked") instead of green.

It runs in the `homelab-jobs` image as a second container, `inky-dashboard`
(`../nas-jobs`); the nightly build is the scheduler's `inky` job at 04:30. AI
credits come from `credits-health.json` (the server's `credits-check`), and a
trend appears after a few nights (`credits-history.json`, one row per day).

## Setup

```sh
cp deploy.env.example .deploy.env     # INKY_TOKEN (openssl rand -hex 16), HA_URL, HA_TOKEN, DNS_IP, GATEWAY_IP
cd ../nas-jobs && ./deploy            # ships the image, inky.env, starts both containers
curl -H "X-Inky-Token: $INKY_TOKEN" http://<server>:8091/page/home

cp frame/secrets.py.example frame/secrets.py   # WiFi, DASH_URL, DASH_TOKEN
# copy frame/*.py to the Pico (Thonny / mpremote); main.py runs at boot
```

Home Assistant's token: Profile > Security > Long-lived access tokens. Without
`HA_URL`/`HA_TOKEN` button A says so on screen.

## Checking a layout

```sh
HOMELAB_STATUS_DIR=~/.homelab/status INKY_DIR=/tmp/inky python3 server.py --build
uv run --with pillow python preview.py /tmp/inky/home.json /tmp/home.png
python3 -m unittest tests
```

The preview approximates the Pico's 8-px bitmap font; check real pixels on the
panel once.

## Security tile

The nightly build asks CISA's KEV feed and NVD (`security.py`). It counts what is
new *for this stack*: KEV entries naming something in `watchlist.txt`, and NVD
CVEs at CVSS 7+ matching a watchlist keyword. Other KEV entries (several a day)
are only counted, never coloured. A source that cannot be reached shows amber
("could not check"), never "nothing new". Edit `watchlist.txt` and redeploy
`nas-jobs` to change what is watched; NVD allows 5 requests per 30 s without a
key, so the build paces itself (about a minute).

## Backups and recovery

- **Server side:** `/share/Container/homelab-jobs` (the compose file, `inky.env`,
  `data/inky/` with the prepared pages, the credit history and last night's
  security result) is inside the nightly `m920q-backup` archive like every other
  app folder. Nothing in it is irreplaceable: the pages are rebuilt each night
  and the credit history just starts again. The image is not in the archive;
  `nas-jobs/./deploy` rebuilds it.
- **Source:** this directory is part of the `homelab` repo, so the daily source
  copy covers it. That copy leaves out git-ignored files, so **`.deploy.env` and
  `frame/secrets.py` are not in it.** `.deploy.env` can be rebuilt from
  `inky.env` in the server archive (same keys); `frame/secrets.py` is the WiFi
  password plus `DASH_URL` and `DASH_TOKEN`, and is also on the Pico.
- **The Pico:** `mpremote fs cat secrets.py` reads it back. The previous family
  calendar firmware is in `family_calendar/_inkyframe/` and runs unchanged if
  copied back (its `NAS_URL` is the old calendar server).
- **Restore from scratch:** `cp deploy.env.example .deploy.env`, fill it in,
  `cd ../nas-jobs && ./deploy`, then copy `frame/*.py` and `secrets.py` to the Pico.

## Known gaps

- Container state is the host timer's (`homelab-status.timer`), so button B shows
  it as of its last run (the page says when); health is probed on the press.
- The credit trend line needs three nights of history before it appears.
