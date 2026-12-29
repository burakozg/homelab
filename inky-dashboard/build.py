"""Turn the homelab's status snapshot into pages for the Inky Frame 7.3".

The frame is a Pico: it cannot lay out text, and every second it is awake costs
battery. So the server decides *what* is on each page and *where*, and the frame
only paints rectangles and lines. A page is a small JSON document:

    {"page": "home", "title": "Homelab", "asof": "03:02", "tiles": [TILE, ...]}
    TILE = {"r": [x, y, w, h], "title": "BACKUPS", "tone": "good|warn|bad|info",
            "big": "OK", "lines": [[text, tone, fill], ...], "spark": [numbers]}

`tone` colours the tile's header bar; a line's `tone` colours its text, and its
optional `fill` (0..1) draws a bar under it. Everything is folded to ASCII — the
frame's bitmap font has no glyphs beyond 32..126 (the family calendar learned
that with Turkish and Swedish letters).

Nothing here reads a file or the network except `record_credits`, so every page
function is a plain function of the snapshot and is tested as such.

Layout: 800x480 panel, a 30 px title bar the frame draws itself, the tiles in
y 34..458, and 18 px at the bottom for the button labels.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PAGES = ("home", "ha", "servers", "backups", "dev", "outlook")
#: Button -> page. Pressing the open page's button again goes back to home;
#: that rule lives in the frame (it is the one that knows what it is showing).
BUTTONS = {"a": "ha", "b": "servers", "c": "backups", "d": "dev", "e": "outlook"}

#: Offsite/local backups older than this are not "OK" even if the check passed.
STALE_HOURS = 30
STALE_SECURITY_HOURS = 36

COLS = (4, 404)
TILE_W = 392


def ascii_fold(text: Any) -> str:
    s = unicodedata.normalize("NFKD", str(text))
    for src, dst in (("—", "-"), ("–", "-"), ("…", "..."), ("•", "*")):
        s = s.replace(src, dst)
    return s.encode("ascii", "ignore").decode("ascii")


def line(text: Any, tone: str = "", fill: float | None = None) -> list[Any]:
    out: list[Any] = [ascii_fold(text), tone]
    if fill is not None:
        out.append(round(max(0.0, min(1.0, fill)), 2))
    return out


def tile(r: tuple[int, int, int, int], title: str, tone: str, big: str = "",
         lines: list[list[Any]] | None = None, spark: list[float] | None = None) -> dict[str, Any]:
    t: dict[str, Any] = {"r": list(r), "title": ascii_fold(title), "tone": tone,
                         "big": ascii_fold(big), "lines": lines or []}
    if spark and len(spark) >= 3:
        t["spark"] = [round(v, 2) for v in spark]
    return t


def worst(*tones: str) -> str:
    for t in ("bad", "warn", "good"):
        if t in tones:
            return t
    return "info"


def page(name: str, title: str, tiles: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    return {"page": name, "title": ascii_fold(title), "asof": now.strftime("%H:%M"),
            "date": now.strftime("%a %d %b"), "tiles": tiles}


# ── reading the snapshot ─────────────────────────────────────────────────────


def _apps(snap: dict[str, Any]) -> dict[str, Any]:
    return (snap.get("fast") or {}).get("apps") or {}


def app_problem(a: dict[str, Any]) -> tuple[str, str] | None:
    """(tone, why) when an app is not fine; None when it is.

    The same verdict the Status page gives: a running container that merely
    times out is "warn" (busy), not "bad" (down).
    """
    box = a.get("container") or {}
    state = box.get("state")
    if state is not None and state != "running":
        return ("bad", state)
    h = a.get("health") or {}
    if h.get("probed") and not h.get("ok"):
        if state == "running" and "Timeout" in str(h.get("error") or ""):
            return ("warn", "slow to answer")
        if h.get("failing_checks"):
            return ("bad", "failing: " + ", ".join(h["failing_checks"]))
        return ("bad", "unhealthy")
    return None


def _hours(a: Any) -> float | None:
    return a if isinstance(a, (int, float)) else None


SHORT = {"Server archive on the NAS": "NAS server archive", "Vault dumps on the NAS": "NAS vault dumps",
         "Source code copy on the NAS": "NAS source copy", "Pi backup on the NAS": "NAS Pi backup",
         "Last nightly backup run": "last nightly run", "Last vault dump transfer": "last dump transfer",
         "Last weekly Pi backup run": "last Pi backup run"}


def backup_view(snap: dict[str, Any]) -> tuple[str, list[list[Any]]]:
    """(tone, lines) for backups: what is wrong first, then what is fine."""
    b = (snap.get("fast") or {}).get("backups") or {}
    problems: list[list[Any]] = []
    fine: list[list[Any]] = []
    for db, d in sorted((b.get("databases") or {}).items()):
        age = _hours(d.get("age_hours"))
        if age is None:
            problems.append(line(f"{db}: no dump", "bad"))
        elif d.get("stale") or age > STALE_HOURS:
            problems.append(line(f"{db} dump {age:.0f}h old", "bad"))
        else:
            fine.append(line(f"{db} dump {age:.0f}h old", "good"))
    off = b.get("offsite")
    if off is None:
        problems.append(line("offsite never checked", "warn"))
    elif off.get("error"):
        problems.append(line("offsite unreadable", "warn"))
    else:
        for c in off.get("checks") or []:
            if not c.get("ok"):
                problems.append(line(SHORT.get(c.get("name"), c.get("name", "offsite check")), "bad"))
        if (off.get("age_hours") or 0) > 6:
            problems.append(line(f"check is {off['age_hours']:.0f}h old", "warn"))
        if not any(not c.get("ok") for c in off.get("checks") or []):
            fine.append(line("offsite copies fresh", "good"))
    tone = worst(*(l[1] for l in problems)) if problems else "good"
    return tone, problems + fine


def credits_view(snap: dict[str, Any]) -> tuple[str, list[list[Any]], list[dict[str, Any]]]:
    c = (snap.get("fast") or {}).get("credits") or {}
    providers = c.get("providers") or []
    if not providers:
        return "warn", [line("no balance reading", "warn")], []
    lines: list[list[Any]] = []
    tones: list[str] = []
    for p in providers:
        total, left = p.get("total") or 0, p.get("remaining")
        frac = (left / total) if total and left is not None else None
        if p.get("state") == "low":
            tone = "bad"
        elif p.get("state") == "unknown" or frac is None:
            tone = "warn"
        else:
            tone = "warn" if frac < 0.3 else "good"
        tones.append(tone)
        if p.get("unit") == "USD" and left is not None:
            text = f"{p['name']} ${left:.2f}/${total:.0f}"
        elif left is not None:
            text = f"{p['name']} {left / 1000:.1f}k/{total / 1000:.0f}k"
        else:
            text = f"{p['name']} unreadable"
        lines.append(line(text, tone, frac))
    return worst(*tones), lines, providers


def drift_view(snap: dict[str, Any]) -> tuple[str, list[list[Any]], int]:
    """Apps whose deployed code or working tree is not what main says."""
    out: list[list[Any]] = []
    tones: list[str] = []
    for name, a in sorted(_apps(snap).items()):
        rev, repo = a.get("revision") or {}, a.get("repo") or {}
        notes = []
        if rev.get("state") == "behind":
            notes.append(f"{rev.get('commits_ahead')} behind")
        elif rev.get("state") == "unknown":
            notes.append("rev unknown")
        if repo.get("dirty"):
            notes.append(f"{repo['dirty']} uncommitted")
        if repo.get("unpushed"):
            notes.append(f"{repo['unpushed']} unpushed")
        if notes:
            tone = "warn"
            tones.append(tone)
            out.append(line(f"{name}: " + ", ".join(notes), tone))
    return (worst(*tones) if tones else "good"), out, len(out)


def tests_line(snap: dict[str, Any]) -> list[Any]:
    tests = (snap.get("slow") or {}).get("tests") or {}
    ran = [t for t in tests.values() if t.get("ran")]
    if not ran:
        return line("tests: no run recorded", "warn")
    passed = sum(t.get("passed") or 0 for t in ran)
    failed = sum(t.get("failed") or 0 for t in ran)
    return line(f"tests: {passed} passed, {failed} failed", "bad" if failed else "good")


def digest_line(snap: dict[str, Any]) -> list[Any]:
    run = ((_apps(snap).get("security-digest") or {}).get("extra") or {}).get("run") or {}
    if not run:
        return line("security digest: no run recorded", "warn")
    when = str(run.get("last_run") or "")[11:16]
    ok = run.get("status") == "success"
    return line(f"security digest {run.get('status', '?')} {when}, {run.get('items_processed', '?')} items",
                "good" if ok else "bad")


def security_view(sec: dict[str, Any] | None, now: datetime) -> tuple[str, list[list[Any]], list[Any]]:
    """(tone, detail lines, one-line summary) from security.collect's result.

    Missing or old data is amber, never green: "nothing new" must mean the
    sources were asked recently and answered.
    """
    if not sec:
        return "warn", [line("security not checked yet", "warn")], line("security: not checked yet", "warn")
    try:
        age_h = (now.astimezone(UTC) - datetime.fromisoformat(sec["checked_at"])).total_seconds() / 3600
    except (KeyError, ValueError, TypeError):
        age_h = 1e9
    kev, watch = sec.get("kev"), sec.get("watch")
    lines: list[list[Any]] = []
    tone = "good"
    mine = [k for k in kev or [] if k.get("mine")]
    for k in mine:
        lines.append(line(f"KEV {k['id']} {k['product'] or k['vendor']}", "warn"))
        tone = worst(tone, "warn")
    for w in watch or []:
        t = "bad" if w["score"] >= 9 else "warn"
        lines.append(line(f"{w['id']} {w['score']:.1f} {w['keyword']}", t))
        tone = worst(tone, t)
    others = len(kev or []) - len(mine)
    if others:
        lines.append(line(f"{others} other exploited CVEs (KEV), not your stack", ""))
    if sec.get("unscored"):
        lines.append(line(f"{sec['unscored']} new stack CVEs not scored yet", ""))
    missing = [n for n, v in (("KEV", kev), ("stack", watch)) if v is None]
    if missing:
        lines.append(line("could not check: " + ", ".join(missing), "warn"))
        tone = worst(tone, "warn")
    if age_h > STALE_SECURITY_HOURS:
        lines.append(line(f"last checked {age_h:.0f}h ago", "warn"))
        tone = worst(tone, "warn")
    if not lines:
        lines = [line("nothing new", "good")]
    yours = "?" if kev is None and watch is None else str(len(mine) + len(watch or []))
    return tone, lines, line(f"security: {yours} on your stack, {'?' if kev is None else len(kev)} KEV new", tone)


_AGE = re.compile(r"([\d.]+) h old")


def plain_detail(detail: Any, ok: bool) -> str:
    """The useful part of a backup check's detail string, in few words."""
    text = str(detail or "")
    ages = [float(a) for a in _AGE.findall(text)]
    if ages:
        out = (f"copies up to {max(ages):.0f}h old" if len(ages) > 1 else f"newest copy {ages[0]:.0f}h old")
        return out + (" - STALE" if "STALE" in text or not ok else "")
    if text.strip().lower() == "success":
        return "ran fine" if ok else "did not succeed"
    return text[:40]


# ── history (the one thing that is not a pure function) ──────────────────────


def record_credits(snap: dict[str, Any], path: Path, today: str, keep: int = 60) -> dict[str, dict[str, float]]:
    """Append today's balances to a small history file and return it.

    The balance endpoints only know *now*; a trend needs yesterday too, so the
    nightly build keeps one row per day. Re-running on the same day replaces
    that day's row instead of adding one.
    """
    try:
        hist = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hist = {}
    row = {p["name"]: p["remaining"] for p in (((snap.get("fast") or {}).get("credits") or {}).get("providers") or [])
           if isinstance(p.get("remaining"), (int, float))}
    if row:
        hist[today] = row
    hist = dict(sorted(hist.items())[-keep:])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(hist), encoding="utf-8")
    tmp.replace(path)
    return hist


def series(hist: dict[str, dict[str, float]], name: str) -> list[float]:
    return [row[name] for _, row in sorted(hist.items()) if name in row]


# ── the pages ────────────────────────────────────────────────────────────────


def home(snap: dict[str, Any], hist: dict[str, dict[str, float]], now: datetime,
         sec: dict[str, Any] | None = None) -> dict[str, Any]:
    apps = _apps(snap)
    bad = [(n, p) for n, a in sorted(apps.items()) if (p := app_problem(a))]
    svc_tone = worst(*(p[0] for _, p in bad)) if bad else ("good" if apps else "warn")
    svc_lines = [line(f"{n}: {p[1]}", p[0]) for n, p in bad[:6]] or [line("all up and answering", "good")]

    b_tone, b_lines = backup_view(snap)
    c_tone, c_lines, providers = credits_view(snap)
    d_tone, d_lines, d_count = drift_view(snap)
    spark = series(hist, "OpenRouter")

    return page("home", "Homelab", [
        tile((COLS[0], 34, TILE_W, 190), "SERVICES", svc_tone, f"{len(apps) - len(bad)}/{len(apps)}", svc_lines),
        tile((COLS[1], 34, TILE_W, 190), "BACKUPS", b_tone, "OK" if b_tone == "good" else "CHECK", b_lines[:6]),
        tile((COLS[0], 228, TILE_W, 170), "AI CREDITS", c_tone, "", c_lines, spark),
        tile((COLS[1], 228, TILE_W, 170), "CODE DRIFT", d_tone, str(d_count) if d_count else "0", d_lines[:5]),
        tile((COLS[0], 402, 2 * TILE_W + 8, 56), "", "info", "", [tests_line(snap), security_view(sec, now)[2]]),
    ], now)


def backups_detail(snap: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Every check, with its own text. Used by the nightly page and by button C."""
    b = (snap.get("fast") or {}).get("backups") or {}
    tone, lines = backup_view(snap)
    checks = []
    for c in ((b.get("offsite") or {}).get("checks") or []):
        name = SHORT.get(c.get("name"), c.get("name", "check"))
        checks.append(line(name, "good" if c.get("ok") else "bad"))
        checks.append(line("  " + plain_detail(c.get("detail"), bool(c.get("ok"))), ""))
    return page("backups", "Backups", [
        tile((COLS[0], 34, TILE_W, 424), "VAULT AND SUMMARY", tone, "", lines),
        tile((COLS[1], 34, TILE_W, 424), "OFFSITE CHECKS", tone, "", checks[:20]),
    ], now)


def dev(snap: dict[str, Any], hist: dict[str, dict[str, float]], now: datetime) -> dict[str, Any]:
    d_tone, d_lines, _ = drift_view(snap)
    c_tone, c_lines, _ = credits_view(snap)
    return page("dev", "Code and spend", [
        tile((COLS[0], 34, TILE_W, 424), "CODE DRIFT", d_tone, "", d_lines[:18] or [line("everything deployed matches main", "good")]),
        tile((COLS[1], 34, TILE_W, 424), "AI CREDITS", c_tone, "", c_lines, series(hist, "OpenRouter")),
    ], now)


def outlook(snap: dict[str, Any], now: datetime, cert_days: int | None = None,
            sec: dict[str, Any] | None = None) -> dict[str, Any]:
    pk = (snap.get("slow") or {}).get("packages") or {}
    outdated = [line(f"{n}: {p['count']} outdated", "warn") for n, p in sorted(pk.items())
                if p.get("checked") and p.get("count")]
    cert: list[list[Any]] = []
    if cert_days is not None:
        cert = [line(f"certificate valid {cert_days} more days",
                     "bad" if cert_days < 10 else "warn" if cert_days < 21 else "good")]
    sec_tone, sec_lines, _ = security_view(sec, now)
    vh = (snap.get("fast") or {}).get("vault_health") or {}
    vault: list[list[Any]] = []
    if vh:
        found = {"duplicate keys": len(vh.get("duplicate_key_notes") or []),
                 "near-duplicates": len(vh.get("near_duplicate_groups") or []),
                 "stubs": len(vh.get("stubs") or []) + len(vh.get("human_owned_stubs") or [])}
        left = [f"{n} {k}" for k, n in found.items() if n]
        vault = [line("vault doctor: " + (", ".join(left) if left else "all clean"), "warn" if left else "good")]
    return page("outlook", "Outlook", [
        tile((COLS[0], 34, TILE_W, 190), "SECURITY", sec_tone, str(len(sec_lines)) if sec_tone != "good" else "",
             sec_lines[:6]),
        tile((COLS[0], 228, TILE_W, 230), "PACKAGES", "warn" if outdated else "good", "",
             outdated[:8] or [line("nothing outdated", "good")]),
        tile((COLS[1], 34, TILE_W, 424), "HOUSEKEEPING", "info", "",
             [tests_line(snap), digest_line(snap), *cert, *vault]),
    ], now)


def nightly(snap: dict[str, Any], hist: dict[str, dict[str, float]], now: datetime,
            cert_days: int | None = None, sec: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Every page the night can prepare, by name."""
    return {
        "home": home(snap, hist, now, sec),
        "backups": backups_detail(snap, now),
        "dev": dev(snap, hist, now),
        "outlook": outlook(snap, now, cert_days, sec),
    }


def now_local() -> datetime:
    return datetime.now(UTC).astimezone()
