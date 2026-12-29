#!/usr/bin/env python3
"""What the Inky Frame fetches.

    server.py                 serve on $INKY_PORT (default 8090), forever
    server.py --build         build tonight's pages into $INKY_DIR and exit
                              (the scheduler runs this nightly)

    GET /page/<name>          home | backups | dev | outlook  -> the prepared page
                              ha | servers | backups?live=1   -> worked out now
    GET /healthz              200 "ok", no token

Every other path needs the token, as `?token=` or `X-Inky-Token`. It is a LAN
device on a LAN port, so this is a latch against a stray request, not a vault.

A prepared page is a file, so a button press for one costs the frame a
download and nothing else. The live pages run probes and can take ~20 s; the
frame waits longer for them.
"""

from __future__ import annotations

import hmac
import json
import os
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "status"))

import build  # noqa: E402
import live  # noqa: E402
import security  # noqa: E402

OUT = Path(os.environ.get("INKY_DIR", "/data/inky"))
WATCHLIST = Path(os.environ.get("INKY_WATCHLIST", Path(__file__).resolve().parent / "watchlist.txt"))
TOKEN = os.environ.get("INKY_TOKEN", "")
DOMAIN = os.environ.get("HOMELAB_DOMAIN") or None
#: A prepared page older than this is rebuilt on request instead of served.
MAX_AGE_HOURS = 26


def snapshot() -> dict:
    from collect import load  # imported late: it reads HOMELAB_STATUS_DIR at import

    return load()


def build_nightly(now: datetime | None = None) -> list[str]:
    """Write every prepared page. Returns the names written."""
    now = now or build.now_local()
    OUT.mkdir(parents=True, exist_ok=True)
    snap = snapshot()
    hist = build.record_credits(snap, OUT / "credits-history.json", now.strftime("%Y-%m-%d"))
    days = live.cert_days(f"traefik.{DOMAIN}") if DOMAIN else None
    sec = security.collect(security.read_watchlist(WATCHLIST))
    if sec["kev"] is not None or sec["watch"] is not None:
        security.save(sec, OUT / "security.json")
    else:
        # Both sources failed: keep last night's answer (it ages, and says so)
        # rather than replace it with nothing.
        sec = security.load(OUT / "security.json") or sec
    pages = build.nightly(snap, hist, now, days, sec)
    for name, doc in pages.items():
        tmp = OUT / f"{name}.json.tmp"
        tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        tmp.replace(OUT / f"{name}.json")
    return sorted(pages)


def prepared(name: str) -> dict | None:
    path = OUT / f"{name}.json"
    try:
        age_h = (datetime.now().timestamp() - path.stat().st_mtime) / 3600
        if age_h > MAX_AGE_HOURS:
            raise OSError("stale")
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        try:
            build_nightly()
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def fresh_snapshot() -> dict:
    """The saved snapshot with this minute's probes laid over it.

    Only the cheap, network-only probes: each app's health, and the backup and
    credit files. The vault scans are skipped on purpose - they page through the
    whole vault and would turn a button press into a minute-long wait.
    """
    import concurrent.futures

    import collect
    from registry import APPS

    def one(app):
        return app.name, {"health": collect.probe_health(app), "extra": collect.probe_extra(app)}

    snap = snapshot()
    fast = dict(snap.get("fast") or {})
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        probed = dict(pool.map(one, APPS))
    fast["apps"] = {n: {**a, **(probed.get(n) or {})} for n, a in (fast.get("apps") or {}).items()}
    fast["backups"] = {**collect.backups(), "offsite": collect.offsite_backups()}
    fast["credits"] = collect.credit_balances()
    return {**snap, "fast": fast}


def live_page(name: str, now: datetime) -> dict | None:
    if name == "ha":
        return live.home_assistant(os.environ.get("HA_URL"), os.environ.get("HA_TOKEN"), now)
    if name == "servers":
        net = live.network_lines(DOMAIN, os.environ.get("DNS_IP"), os.environ.get("GATEWAY_IP"))
        return live.servers(fresh_snapshot(), net, now)
    if name == "backups":
        return build.backups_detail(fresh_snapshot(), now)
    return None


def get_page(name: str, want_live: bool = False) -> dict | None:
    now = build.now_local()
    if name in ("ha", "servers") or (name == "backups" and want_live):
        try:
            return live_page(name, now)
        except Exception as exc:  # noqa: BLE001 - the frame must get *a* page
            return build.page(name, name, [build.tile((4, 34, 792, 120), "ERROR", "bad", "",
                                                      [build.line(f"{type(exc).__name__}: {exc}"[:60], "bad")])], now)
    if name in build.PAGES:
        return prepared(name)
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "inky-dashboard"

    def log_message(self, fmt: str, *args: object) -> None:  # one line per request, to stdout
        print(f"{self.address_string()} {fmt % args}", flush=True)

    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorised(self, qs: dict[str, list[str]]) -> bool:
        given = self.headers.get("X-Inky-Token") or (qs.get("token") or [""])[0]
        return bool(TOKEN) and hmac.compare_digest(given.encode(), TOKEN.encode())

    def do_GET(self) -> None:  # noqa: N802 - the http.server name
        url = urlparse(self.path)
        qs = parse_qs(url.query)
        if url.path == "/healthz":
            return self._send(200, b"ok", "text/plain")
        if not self.authorised(qs):
            return self._send(401, b'{"error":"token"}')
        parts = url.path.strip("/").split("/")
        if len(parts) != 2 or parts[0] != "page":
            return self._send(404, b'{"error":"not found"}')
        doc = get_page(parts[1], want_live=qs.get("live") == ["1"])
        if doc is None:
            return self._send(404, b'{"error":"no such page"}')
        self._send(200, json.dumps(doc, separators=(",", ":")).encode())


def main() -> int:
    if "--build" in sys.argv:
        names = build_nightly()
        print("built:", ", ".join(names))
        return 0
    if not TOKEN:
        print("INKY_TOKEN is not set — refusing to serve", file=sys.stderr)
        return 2
    port = int(os.environ.get("INKY_PORT", "8090"))
    print(f"serving on :{port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()  # noqa: S104 - container port
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
