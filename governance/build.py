#!/usr/bin/env python3
"""Build the governance site: status, architecture and models, as static files.

    ./build.py                 write deploy-out/site/ — architecture and models
    ./build.py --out DIR       write somewhere else
    ./build.py --status-only   write only index.html (the NAS runs this)

Two builders, because the pages have different sources. Architecture and models
read the repos and so can only be built on the Mac. Status is generated from the
collector's snapshot and is rebuilt on the NAS by the homelab-jobs container after
every live run, so it keeps refreshing with the Mac shut. It is only ever as fresh
as that run — every age on the page is re-computed in the browser against the
viewer's clock, and a banner appears when the snapshot is older than the
collector's own stale threshold. Architecture is hand-maintained
(content/architecture.*). The models page joins two things: the model ids found
in the repos' config files (so it cannot drift from what is configured) and a
hand-maintained hardware table, flagging any configured id the table does not
cover.

Nothing here knows a hostname or address; the site holds no secrets, and the
hosting side (nginx behind Traefik's login gate) is configured in ./deploy.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "status"))

import registry  # noqa: E402
from collect import load  # noqa: E402
from render import AGE_JS, FONTS, STYLE, e, render_body  # noqa: E402

PAGES = (
    ("index.html", "/", "Status"),
    ("architecture.html", "/architecture", "Architecture"),
    ("models.html", "/models", "Models"),
    ("llm.html", "/llm", "LLM manager"),
)

NAV_CSS = """
body{margin:0;background:var(--paper);color:var(--ink);font-family:"IBM Plex Sans",system-ui,sans-serif;-webkit-font-smoothing:antialiased;}
nav.gov{display:flex;align-items:center;gap:6px;padding:10px 26px;border-bottom:1px solid var(--line);background:var(--panel);
  font-family:"IBM Plex Mono",monospace;font-size:12px;position:sticky;top:0;z-index:5;}
nav.gov b{letter-spacing:.14em;text-transform:uppercase;color:var(--ink-3);font-size:10.5px;margin-right:14px;font-weight:600;}
nav.gov a{color:var(--ink-2);text-decoration:none;padding:5px 12px;border-radius:6px;}
nav.gov a:hover{background:var(--panel-2);color:var(--ink);}
nav.gov a[aria-current]{background:var(--panel-2);color:var(--ink);font-weight:600;}
#stale{display:none;background:var(--bad-bg);color:var(--bad);border-bottom:1px solid var(--bad);padding:9px 26px;font-size:13px;font-weight:500;}
#stale.on{display:block;}
td.mono{font-family:"IBM Plex Mono",monospace;font-size:12.5px;}
sup.fn{color:var(--warn);font-weight:600;cursor:default;}
p.lede{margin:7px 0 0;color:var(--ink-2);font-size:15px;max-width:72ch;line-height:1.45;}
"""

STALE_JS = """
(function(){
  var el=document.querySelector("[data-ts][data-stale-min]"),b=document.getElementById("stale");
  if(!el||!b)return;
  function check(){
    var m=(Date.now()-Date.parse(el.getAttribute("data-ts")))/60000;
    if(m>+el.getAttribute("data-stale-min")){
      b.textContent="This page has not been refreshed for "+el.textContent.replace(" ago","")+
        " — the collector has not run. Treat everything below as old.";
      b.classList.add("on");
    }else b.classList.remove("on");
  }
  check(); setInterval(check,60000);
})();
"""


def page(current: str, title: str, css: str, body: str, js: str = "") -> str:
    links = "".join(
        f'<a href="{href}"{" aria-current=\"page\"" if f == current else ""}>{label}</a>'
        for f, href, label in PAGES
    )
    return (
        f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{e(title)} · Homelab</title>\n{FONTS}\n"
        f"<style>\n{STYLE}\n{css}\n{NAV_CSS}</style></head><body>\n"
        f'<nav class="gov"><b>Homelab</b>{links}</nav>\n'
        f'<div id="stale" role="alert"></div>\n{body}\n'
        f"<script>{AGE_JS}\n{js}</script></body></html>\n"
    )


def status_page() -> str:
    snap = load()
    if not snap:
        body = '<div class="wrap"><section><h2>No snapshot</h2><p>Run ./status.sh first.</p></section></div>'
    else:
        _, body = render_body(snap)
    return page("index.html", "Status", "", body, STALE_JS)


def architecture_page() -> str:
    css = (HERE / "content" / "architecture.css").read_text()
    body = (HERE / "content" / "architecture.html").read_text()
    body = body.replace("@@CODEBASES@@", str(len({a.repo for a in registry.APPS})))
    body = body.replace("@@INSTANCES@@", str(len(registry.APPS)))
    return page("architecture.html", "Architecture", css, body)


# model, generation, rerank, embedding, accuracy_model and friends all end up
# as `<key>: <id>`; ASR and TTS ids carry no slash, so the value test is "looks
# like an id" rather than "contains a vendor".
_KEY = re.compile(r"^\s*(?:-\s*)?(\w*model\w*|generation|rerank|embedding)\s*:\s*([A-Za-z][\w./:-]*)\s*(?:#.*)?$")


# What each configured model is for. Keyed by (app, section path) where the
# path is the YAML keys above the model joined with dots, minus the
# primary/fallbacks plumbing; a bare key (`image_model`) is its own path. The
# description cannot be read from a config file, so it is maintained here — an
# entry that is missing renders the raw path instead, and a test keeps every
# configured model covered.
TASKS: dict[tuple[str, str], str] = {
    ("intake-digest", "transcription.model"): "Speech-to-text for video audio (first pass)",
    ("intake-digest", "transcription.accuracy_model"): "Speech-to-text re-run when accuracy matters",
    ("intake-digest", "llm.tiers.map"): "Summarise each transcript or document chunk (the volume pass)",
    ("intake-digest", "llm.tiers.reduce"): "Merge the chunk summaries into one digest (single call)",
    ("intake-digest", "llm.tiers.vision"): "Read scanned PDF pages: image to text",
    ("podcast-digest", "llm.tiers.tier0"): "Triage: score episodes against the interest profile",
    ("podcast-digest", "llm.tiers.tier1"): "Summarise the episodes that pass triage",
    ("podcast-digest", "asr.model"): "Speech-to-text for episode audio",
    ("podcast-digest", "tts.model"): "Text-to-speech: read digests aloud",
    ("security-digest", "llm.model"): "Categorise and summarise feed items into the digest",
    ("shortlist", "llm.chat"): "Conversation and judgement (chat)",
    ("shortlist", "llm.extract"): "Extract structured product data: high volume, cheap tier",
    ("taster", "image_model"): "Vision: reads photos and labels (captures, shop-mode lookups)",
    ("taster", "text_model"): "Reasoning, tool-calling and JSON jobs: chat, lookups, maintenance plans, pairings",
    ("vault-ask", "models.generation"): "Write the answer to a question from the retrieved notes",
    ("vault-ask", "models.rerank"): "Re-order retrieved passages by relevance",
    ("vault-ask", "models.embedding"): "Embed notes and questions for semantic search",
}

_KEY_LINE = re.compile(r"^(\s*)(?:-\s+)?([A-Za-z_]\w*)\s*:")
_PLUMBING = {"primary", "fallbacks"}


def configured_models(projects: Path) -> list[tuple[str, str, str, str]]:
    """(where, key, model id, section path) for every model named in a repo's config.yaml."""
    found: list[tuple[str, str, str, str]] = []
    patterns = ("*/config.yaml", "*/backend/config.yaml", "*/instances/*/config.yaml")
    paths = sorted({p for pat in patterns for p in projects.glob(pat)})
    for path in paths:
        rel = path.relative_to(projects)
        where = "/".join(x for x in rel.parts[:-1] if x != "backend")
        stack: list[tuple[int, str]] = []  # (indent, key) of the sections we are inside
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            k = _KEY_LINE.match(line)
            if k:
                indent = len(k.group(1))
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                if line.rstrip().endswith(":") or re.search(r":\s*#", line) and not line.split("#")[0].split(":", 1)[1].strip():
                    stack.append((indent, k.group(2)))
            m = _KEY.match(line)
            if m and m.group(2) not in ("null", "true", "false"):
                section = ".".join(key for _, key in stack if key not in _PLUMBING)
                found.append((where, m.group(1), m.group(2).removeprefix("openrouter/"), section))
    return found


def task_for(where: str, key: str, section: str) -> str | None:
    app = where.split("/")[0]
    for path in (f"{section}.{key}" if section else key, section, key):
        if path and (app, path) in TASKS:
            return TASKS[(app, path)]
    return None


_ROW = re.compile(r'<tr><th scope="row">(.*?)</th><td[^>]*>(.*?)</td>', re.S)


def params_by_model(hardware: str) -> list[tuple[str, str]]:
    """(row label text, parameter count) for each row of the hardware table."""
    rows = []
    for label, params in _ROW.findall(hardware):
        plain = lambda x: html.unescape(re.sub(r"<[^>]+>", " ", x)).strip()
        rows.append((plain(label).lower(), plain(params)))
    return rows


def params_for(model: str, rows: list[tuple[str, str]]) -> str | None:
    pat = re.compile(rf"(?<![\w./-]){re.escape(model.lower())}(?![\w.-])")
    return next((params for label, params in rows if pat.search(label)), None)


def central_mapping() -> str:
    """The llm-manager registry as a table, from the copy `./deploy publish` pulled."""
    path = HERE / "deploy-out" / "llm-state.json"
    try:
        state = json.loads(path.read_text())
        profiles, assignments, seen = state["profiles"], state["assignments"], state.get("seen", {})
    except (OSError, ValueError, KeyError):
        return ""
    live = sum(1 for k in assignments if k in seen)
    rows = []
    for key, a in sorted(assignments.items()):
        p = profiles.get(a["profile"])
        if not p:
            continue
        chain = "<br>".join(e(f"{s['model']}" + ("" if s["provider"] == "openrouter" else f" ({s['provider']})")) for s in p["chain"])
        last = seen.get(key)
        chip = (f'<span class="chip good">asked {e(last[:16].replace("T", " "))}</span>' if last
                else '<span class="chip muted">own config</span>')
        rows.append(
            f'<tr><th scope="row">{e(a["app"])}</th><td>{e(a["task"])}</td>'
            f'<td class="mono">{e(a["profile"])}<small>{e(p["kind"])} · {e(p["tier"])}</small></td>'
            f'<td class="mono">{chain}</td><td>{chip}</td></tr>'
        )
    return f"""<section class="scroll">
  <h2>Central mapping <em>{len(assignments)} tasks · {len(profiles)} profiles · {live} fetching it today</em></h2>
  <p class="lede">What the LLM manager says each task should use. “own config” means the app still
  reads its model from its own <code>config.yaml</code>, so the table above is what it really runs.
  Edit the mapping in the manager, not here.</p>
  <table>
    <thead><tr><th>app</th><th>task</th><th>profile</th><th>models, first wins</th><th>state</th></tr></thead>
    <tbody>
{chr(10).join(rows)}
    </tbody>
  </table>
</section>
"""


def models_page() -> str:
    hardware = (HERE / "content" / "models-hardware.html").read_text()
    plain = html.unescape(re.sub(r"<[^>]+>", " ", hardware)).lower()

    sizes = params_by_model(hardware)
    merged: dict[tuple[str, str], dict] = {}
    for where, key, model, section in configured_models(registry.PROJECTS):
        task = task_for(where, key, section) or f"{section}.{key}".strip(".")
        entry = merged.setdefault((where, model), {"keys": [], "tasks": []})
        if key not in entry["keys"]:
            entry["keys"].append(key)
        if task not in entry["tasks"]:
            entry["tasks"].append(task)

    rows, undocumented = [], 0
    for (where, model), entry in merged.items():
        known = re.search(rf"(?<![\w./-]){re.escape(model.lower())}(?![\w.-])", plain) is not None
        undocumented += not known
        chip = '<span class="chip good">in table</span>' if known else '<span class="chip warn">not in table</span>'
        size = params_for(model, sizes)
        size_cell = e(size) if size and size != "unconfirmed" else '<span class="chip muted">unconfirmed</span>'
        tasks = "<br>".join(e(t) for t in entry["tasks"])
        rows.append(
            f'<tr><th scope="row">{e(where)}</th><td>{tasks}</td>'
            f'<td class="mono">{e(model)}</td><td class="mono">{size_cell}</td><td>{chip}</td></tr>'
        )

    gap = (
        f'<span class="chip warn">{undocumented} not covered by the hardware table</span>'
        if undocumented
        else '<span class="chip good">all covered by the hardware table</span>'
    )
    body = f"""<div class="wrap">
<header>
  <div>
    <p class="eyebrow">Homelab · models</p>
    <h1>Which models run where, and what they would need</h1>
    <p class="lede">Read from each repo's <code>config.yaml</code> when this site was built, then
    compared against a hand-maintained hardware table. A deploy-time environment variable can still
    override a config value on the NAS — the status page, not this one, reports on the running state.</p>
  </div>
</header>
<section class="scroll">
  <h2>Configured today <em>{len(rows)} models · {gap}</em></h2>
  <table>
    <thead><tr><th>app</th><th>used for</th><th>model</th><th>parameters</th><th>hardware table</th></tr></thead>
    <tbody>
{chr(10).join(rows) or '<tr><td colspan="5" class="none">no config files found</td></tr>'}
    </tbody>
  </table>
</section>
{central_mapping()}
{hardware}
</div>"""
    return page("models.html", "Models", "", body)


def llm_page() -> str:
    """The LLM manager's admin page, inside the governance frame.

    The page itself is llm-manager/admin.html (one source); here it only gets the
    shared navigation, and its calls are pointed at /llm/api/, which nginx hands
    to the manager. The login in front of this host is what authorises writes.
    """
    src = (HERE.parent / "llm-manager" / "admin.html").read_text(encoding="utf-8")
    css = re.search(r"<style>(.*?)</style>", src, re.S).group(1)
    body = re.search(r"</style></head><body>(.*?)<script>", src, re.S).group(1)
    js = re.search(r"<script>(.*?)</script>", src, re.S).group(1).replace("'/v1/", "'/llm/api/v1/")
    # Its page-wide rules would restyle the shared nav; scope them to the content.
    css = css.replace("body{margin:0;", "body{").replace("*{box-sizing:border-box}", "*{box-sizing:border-box}")
    return page("llm.html", "LLM manager", css, body, js)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=HERE / "deploy-out" / "site")
    ap.add_argument("--status-only", action="store_true", help="write only index.html")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.status_only:
        built = {"index.html": status_page()}
    else:
        built = {"architecture.html": architecture_page(), "models.html": models_page(), "llm.html": llm_page()}
    for name, text in built.items():
        # Write beside, then rename: nginx serves this file while it is replaced.
        tmp = args.out / f".{name}.tmp"
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(args.out / name)
    if not args.status_only:
        (args.out / "built-at.txt").write_text(datetime.now(UTC).isoformat() + "\n")
    print(f"✓ built {len(built)} page(s) → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
