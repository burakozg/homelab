"""Pages that are worked out when a button is pressed, not the night before.

Each takes its collaborators as arguments (`fetch` for HTTP, `probe` for the
status collector) so the tests never touch a network, and never raises: a press
that ends in a traceback leaves the frame showing nothing new and no reason, so a
failing probe becomes a red line on the page instead.
"""

from __future__ import annotations

import json
import socket
import ssl
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import build
from build import COLS, TILE_W, line, tile

BATTERY_LOW = 20


def http_json(url: str, token: str | None = None, timeout: int = 8) -> Any:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - LAN URL from our own config
        return json.load(r)


def home_assistant(base_url: str | None, token: str | None, now: datetime,
                   fetch: Callable[..., Any] = http_json) -> dict[str, Any]:
    """Is HA up, and what in it is unavailable or running out of battery."""
    if not base_url or not token:
        return build.page("ha", "Home Assistant", [
            tile((COLS[0], 34, 2 * TILE_W + 8, 200), "HOME ASSISTANT", "warn", "",
                 [line("HA_URL / HA_TOKEN not configured on the server", "warn")])], now)
    try:
        states = fetch(base_url.rstrip("/") + "/api/states", token)
    except Exception as exc:  # noqa: BLE001 - any failure is the answer
        return build.page("ha", "Home Assistant", [
            tile((COLS[0], 34, 2 * TILE_W + 8, 200), "HOME ASSISTANT", "bad", "DOWN",
                 [line(f"cannot read it: {type(exc).__name__}", "bad")])], now)

    unavailable = sorted(s["attributes"].get("friendly_name") or s["entity_id"]
                         for s in states if s.get("state") == "unavailable")
    low: list[tuple[float, str]] = []
    for s in states:
        if s.get("attributes", {}).get("device_class") != "battery":
            continue
        try:
            pct = float(s["state"])
        except (TypeError, ValueError):
            continue
        if pct < BATTERY_LOW:
            low.append((pct, s["attributes"].get("friendly_name") or s["entity_id"]))
    low.sort()

    u_lines = [line(n, "bad") for n in unavailable[:14]] or [line("nothing unavailable", "good")]
    if len(unavailable) > 14:
        u_lines.append(line(f"... and {len(unavailable) - 14} more", "bad"))
    b_lines = [line(f"{n}  {p:.0f}%", "bad" if p < 10 else "warn") for p, n in low[:14]] \
        or [line(f"no battery below {BATTERY_LOW}%", "good")]
    return build.page("ha", "Home Assistant", [
        tile((COLS[0], 34, TILE_W, 424), "UNAVAILABLE", "bad" if unavailable else "good",
             str(len(unavailable)), u_lines),
        tile((COLS[1], 34, TILE_W, 424), "LOW BATTERY", "warn" if low else "good", str(len(low)), b_lines),
    ], now)


def tcp_ok(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def cert_days(host: str, timeout: float = 5.0) -> int | None:
    """Days left on the certificate `host` presents on 443, or None."""
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=timeout) as raw, \
                ctx.wrap_socket(raw, server_hostname=host) as tls:
            not_after = tls.getpeercert()["notAfter"]
        end = datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), UTC)
        return (end - datetime.now(UTC)).days
    except (OSError, ssl.SSLError, KeyError, ValueError):
        return None


def network_lines(domain: str | None, dns_ip: str | None, gateway: str | None,
                  resolve: Callable[[str], str] = socket.gethostbyname,
                  tcp: Callable[..., bool] = tcp_ok,
                  days: Callable[[str], int | None] = cert_days) -> list[list[Any]]:
    out: list[list[Any]] = []
    if domain:
        probe = f"traefik.{domain}"
        try:
            resolve(probe)
            out.append(line("DNS: the homelab names resolve", "good"))
        except OSError:
            out.append(line("DNS: the homelab names do NOT resolve", "bad"))
        d = days(probe)
        if d is None:
            out.append(line("certificate: could not be read", "warn"))
        else:
            out.append(line(f"certificate: {d} days left", "bad" if d < 10 else "warn" if d < 21 else "good"))
    if dns_ip:
        out.append(line("dnsmasq answering", "good" if tcp(dns_ip, 53) else "bad"))
    if gateway:
        out.append(line("gateway reachable", "good" if tcp(gateway, 80) else "bad"))
    out.append(line("internet reachable", "good" if tcp("1.1.1.1", 443) else "bad"))
    return out


def _container_age(snap: dict[str, Any]) -> list[Any]:
    """Container state comes from the host's timer, not from this press: say when."""
    raw = (snap.get("fast") or {}).get("deploy_collected_at")
    try:
        when = datetime.fromisoformat(raw).astimezone()
    except (TypeError, ValueError):
        return line("container state: unknown age", "warn")
    hours = (datetime.now(UTC) - when).total_seconds() / 3600
    return line(f"containers as of {when:%H:%M}", "warn" if hours > 3 else "")


def servers(snap: dict[str, Any], net: list[list[Any]], now: datetime) -> dict[str, Any]:
    """Every app with its verdict, plus the network checks. `snap` already holds
    the fresh probes laid over the host's last container-state snapshot."""
    apps = (snap.get("fast") or {}).get("apps") or {}
    rows: list[list[Any]] = []
    bad = 0
    for name, a in sorted(apps.items()):
        p = build.app_problem(a)
        if p:
            bad += 1
            rows.append(line(f"{name}: {p[1]}", p[0]))
        else:
            rows.append(line(name, "good"))
    # Problems first, so a long list never pushes the red rows off the page.
    rows.sort(key=lambda r: r[1] == "good")
    rows = rows[:17] + [_container_age(snap)]
    net_tone = build.worst(*(r[1] for r in net)) if net else "info"
    return build.page("servers", "Servers and network", [
        tile((COLS[0], 34, TILE_W, 424), "APPS", "bad" if bad else "good", f"{len(apps) - bad}/{len(apps)}", rows),
        tile((COLS[1], 34, TILE_W, 424), "NETWORK", net_tone, "", net),
    ], now)
