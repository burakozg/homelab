"""What is newly dangerous: CISA's actively-exploited list plus CVEs for this stack.

Two sources, both fetched by the nightly build (never by a button press):

* CISA KEV: vulnerabilities known to be exploited in the wild. Several new ones
  a day, almost none for this stack, so entries are only flagged `mine` when
  they match the watchlist; the rest are just counted.
* NVD, for each keyword in watchlist.txt: CVEs published in the last day, kept
  when their CVSS base score is 7 or more. Brand-new CVEs often have no score
  yet; they are counted separately as "unscored" instead of being dropped or
  guessed at.

`collect` never raises: a source that fails is recorded in `errors` and the page
says "not checked", because "no new CVEs" and "could not ask" are different news.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
NVD_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
#: NVD allows 5 requests per 30 s without an API key.
NVD_PAUSE = 6.5
MIN_SCORE = 7.0
KEV_DAYS = 2
NVD_HOURS = 26
STALE_HOURS = 36


def get_json(url: str, timeout: int = 30) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "inky-dashboard"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https URLs
        return json.load(r)


def read_watchlist(path: Path) -> list[str]:
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        word = raw.split("#", 1)[0].strip()
        if word:
            out.append(word)
    return out


def best_score(cve: dict[str, Any]) -> float | None:
    scores = [m["cvssData"]["baseScore"]
              for group in (cve.get("metrics") or {}).values() for m in group
              if isinstance(m, dict) and isinstance(m.get("cvssData", {}).get("baseScore"), (int, float))]
    return max(scores) if scores else None


def kev_new(feed: dict[str, Any], today: datetime, watchlist: list[str] | None = None) -> list[dict[str, Any]]:
    """New KEV entries, each marked `mine` when its vendor/product names something
    on the watchlist. KEV adds several entries a day, almost none of them yours, so
    only `mine` is worth colouring a tile for."""
    since = (today - timedelta(days=KEV_DAYS)).strftime("%Y-%m-%d")
    words = [w.lower() for w in watchlist or []]
    out = []
    for v in feed.get("vulnerabilities", []):
        if v.get("dateAdded", "") < since:
            continue
        who = f"{v.get('vendorProject', '')} {v.get('product', '')}".lower()
        out.append({"id": v["cveID"], "vendor": v.get("vendorProject", ""), "product": v.get("product", ""),
                    "mine": any(w in who for w in words)})
    return out


def nvd_hits(keyword: str, data: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """(scored hits at or above MIN_SCORE, count of unscored) for one keyword's reply."""
    hits, unscored = [], 0
    for item in data.get("vulnerabilities", []):
        cve = item.get("cve", {})
        score = best_score(cve)
        if score is None:
            unscored += 1
        elif score >= MIN_SCORE:
            hits.append({"keyword": keyword, "id": cve.get("id", "?"), "score": score})
    return hits, unscored


def collect(watchlist: list[str], now: datetime | None = None,
            fetch: Callable[[str], Any] = get_json, pause: float = NVD_PAUSE) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    out: dict[str, Any] = {"checked_at": now.isoformat(), "kev": None, "watch": None,
                           "unscored": 0, "errors": []}
    try:
        out["kev"] = kev_new(fetch(KEV_URL), now, watchlist)
    except Exception as exc:  # noqa: BLE001 - recorded, never raised
        out["errors"].append(f"KEV: {type(exc).__name__}")

    start = (now - timedelta(hours=NVD_HOURS)).strftime("%Y-%m-%dT%H:%M:%S.000")
    end = now.strftime("%Y-%m-%dT%H:%M:%S.000")
    watch: list[dict[str, Any]] = []
    asked = 0
    for i, word in enumerate(watchlist):
        if i:
            time.sleep(pause)
        qs = urllib.parse.urlencode({"keywordSearch": word, "pubStartDate": start, "pubEndDate": end})
        try:
            hits, unscored = nvd_hits(word, fetch(f"{NVD_URL}?{qs}"))
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"NVD {word}: {type(exc).__name__}")
            continue
        asked += 1
        watch += hits
        out["unscored"] += unscored
    # None (not []) when nothing was answered: "no hits" must mean someone looked.
    out["watch"] = (sorted(watch, key=lambda h: -h["score"]) if asked else None)
    return out


def save(doc: dict[str, Any], path: Path) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc), encoding="utf-8")
    tmp.replace(path)


def load(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
