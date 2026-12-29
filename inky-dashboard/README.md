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

## Known gaps

- Container state is the host timer's (`homelab-status.timer`), so button B shows
  it as of its last run (the page says when); health is probed on the press.
- The credit trend line needs three nights of history before it appears.
