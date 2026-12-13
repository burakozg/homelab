"""Turn a snapshot into the status page.

Information design, not a document: the verdict comes first, state is encoded as
form as well as number, and every section says when it was gathered. Freshness is
rendered as loudly as health, because the failure mode of a dashboard is not
being wrong — it is being *old* and looking current.

Semantic colour (good / warn / bad) is deliberately separate from the accent
hue, so "needs attention" never depends on remembering what the accent means.
"""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from typing import Any

#: Anything older than this is drawn as stale rather than reported as fact.
#: "deploy" is the Mac-side comparison of the NAS with source (container state,
#: revisions, drift). It only refreshes while the Mac is awake, so it is allowed
#: to be older than the live signals before it is drawn as stale.
STALE_MINUTES = {"fast": 90, "slow": 36 * 60, "deploy": 8 * 60}


def _age(iso: str | None) -> tuple[float, str]:
    """(minutes, human) since an ISO timestamp."""
    if not iso:
        return (float("inf"), "never")
    try:
        then = datetime.fromisoformat(iso)
    except ValueError:
        return (float("inf"), "unknown")
    if then.tzinfo is None:
        then = then.replace(tzinfo=UTC)
    mins = (datetime.now(UTC) - then).total_seconds() / 60
    if mins < 1:
        return (mins, "just now")
    if mins < 90:
        return (mins, f"{int(mins)} min ago")
    if mins < 60 * 36:
        return (mins, f"{int(mins / 60)} h ago")
    return (mins, f"{int(mins / 1440)} d ago")


def e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _chip(text: str, tone: str) -> str:
    return f'<span class="chip {tone}">{e(text)}</span>'


def _app_rows(fast: dict[str, Any]) -> str:
    rows = []
    for name, a in sorted(fast.get("apps", {}).items()):
        health, box = a.get("health") or {}, a.get("container") or {}
        rev, repo = a.get("revision") or {}, a.get("repo") or {}

        if not health.get("probed"):
            hchip = _chip("no endpoint", "muted")
        elif health.get("ok"):
            hchip = _chip("healthy", "good")
        else:
            verdict = health_verdict(a)
            tone = verdict[0] if verdict else "bad"
            hchip = _chip("not responding" if tone == "warn" else (health.get("error") or "degraded"), tone)

        state = box.get("state", "absent")
        schip = _chip(state, "good" if state == "running" else "bad")
        restarts = box.get("restarts") or 0
        if restarts:
            schip += " " + _chip(f"{restarts}× restarted", "warn")

        _, started = _age(box.get("started_at"))

        rstate = rev.get("state")
        if rstate == "in-sync":
            rchip = _chip("in sync", "good")
        elif rstate == "dirty":
            rchip = _chip("built from dirty tree", "warn")
        elif rstate == "behind":
            n = rev.get("commits_ahead")
            rchip = _chip(f"{n} commit{'s' if n != 1 else ''} behind" if n else "behind", "warn")
        else:
            rchip = _chip("unknown", "muted")

        flags = []
        if repo.get("dirty"):
            flags.append(_chip(f"{repo['dirty']} uncommitted", "warn"))
        if repo.get("unpushed"):
            flags.append(_chip(f"{repo['unpushed']} unpushed", "warn"))
        cfg = a.get("config") or {}
        if cfg.get("state") == "drifted":
            flags.append(_chip("config edited on NAS", "bad"))
        elif cfg.get("state") == "local-change":
            flags.append(_chip("config changed here, not deployed", "warn"))
        vdb = a.get("vault_db") or {}
        if vdb.get("state") == "wrong":
            flags.append(_chip("wrong vault db", "bad"))
        elif vdb.get("state") == "unknown":
            flags.append(_chip("vault db unconfirmed", "warn"))

        rows.append(
            f"""<tr>
  <th scope="row">{e(name)}<small>{e(repo.get('branch') or '')}</small></th>
  <td>{hchip}</td>
  <td>{schip}<small>up {e(started)}</small></td>
  <td>{rchip}</td>
  <td class="flags">{' '.join(flags) or '<span class="none">—</span>'}</td>
</tr>"""
        )
    return "\n".join(rows)


def _vault_rows(fast: dict[str, Any]) -> str:
    """One row per vault database: what is in it and when it was last dumped."""
    dbs = (fast.get("vault", {}).get("databases") or {})
    dumps = (fast.get("backups", {}).get("databases") or {})
    rows = []
    for db in sorted(set(dbs) | set(dumps)):
        r, d = dbs.get(db) or {}, dumps.get(db)
        live, tombs = r.get("live"), r.get("tombstones")
        # Live notes and tombstones in one cell, because CouchDB's own
        # doc_count is the sum of both and reads as a note count when it is not.
        notes = f"{live:,}" if isinstance(live, int) else "—"
        extra = f"<small>+{tombs:,} deleted</small>" if tombs else ""
        conf, dupes = r.get("conflicts") or 0, r.get("duplicate_suffixed") or 0
        if d:
            backup = _chip(f"{d['age_hours']:.0f} h old", "bad" if d.get("stale") else "good")
            size = f"{d['bytes'] / 1e6:.1f} MB"
        else:
            backup, size = _chip("no backup", "bad"), "—"
        rows.append(
            f'<tr><th scope="row">{e(db)}</th><td>{notes}{extra}</td>'
            f"<td>{_chip(str(conf), 'good' if not conf else 'bad')}</td>"
            f"<td>{_chip(str(dupes), 'good' if not dupes else 'warn')}</td>"
            f"<td>{backup}</td><td>{size}</td></tr>"
        )
    return "\n".join(rows)


#: The server checks twice an hour; older than this means it stopped checking.
OFFSITE_CHECK_STALE_HOURS = 2


def _offsite_alerts(offsite: dict[str, Any] | None) -> list[tuple[str, str]]:
    if offsite is None:
        return []
    if offsite.get("error"):
        return [("bad", f"backup check result {offsite['error']}")]
    out: list[tuple[str, str]] = []
    age = offsite.get("age_hours")
    if age is None or age > OFFSITE_CHECK_STALE_HOURS:
        when = "an unknown time" if age is None else f"{age:.0f} h"
        out.append(("bad", f"backups have not been checked for {when}"))
    for c in offsite.get("checks") or []:
        if not c.get("ok"):
            out.append(("bad", f"{c.get('name')}: {c.get('detail')}"))
    if offsite.get("mail_error"):
        out.append(("warn", f"backup alert mail could not be sent: {offsite['mail_error']}"))
    return out


#: credits-check runs twice an hour; older than this means it stopped.
CREDITS_CHECK_STALE_HOURS = 3


def _credit_alerts(credits: dict[str, Any] | None) -> list[tuple[str, str]]:
    if credits is None:
        return []
    if credits.get("error"):
        return [("warn", f"credit check result {credits['error']}")]
    out: list[tuple[str, str]] = []
    age = credits.get("age_hours")
    if age is None or age > CREDITS_CHECK_STALE_HOURS:
        when = "an unknown time" if age is None else f"{age:.0f} h"
        out.append(("warn", f"credit balances have not been read for {when}"))
    for p in credits.get("providers") or []:
        if p.get("state") == "low":
            out.append(("bad", f"{p.get('name')} credits running low: {p.get('detail')}"))
        elif p.get("state") == "unknown":
            out.append(("warn", f"{p.get('name')} balance unreadable: {p.get('detail')}"))
    if credits.get("mail_error"):
        out.append(("warn", f"credit alert mail could not be sent: {credits['mail_error']}"))
    return out


def _credit_rows(fast: dict[str, Any]) -> str:
    tone = {"good": "good", "low": "bad", "unknown": "muted"}
    label = {"good": "ok", "low": "low", "unknown": "unknown"}
    return "\n".join(
        f'<tr><th scope="row">{e(p.get("name"))}</th>'
        f"<td>{_chip(label.get(p.get('state'), '?'), tone.get(p.get('state'), 'muted'))}</td>"
        f"<td><small>{e(p.get('detail'))}</small></td></tr>"
        for p in (fast.get("credits") or {}).get("providers") or []
    )


def _offsite_rows(fast: dict[str, Any]) -> str:
    offsite = fast.get("backups", {}).get("offsite") or {}
    return "\n".join(
        f'<tr><th scope="row">{e(c.get("name"))}</th>'
        f"<td>{_chip('ok', 'good') if c.get('ok') else _chip('failed', 'bad')}</td>"
        f"<td><small>{e(c.get('detail'))}</small></td></tr>"
        for c in offsite.get("checks") or []
    )


#: A probe that timed out against a *running* container is a different fact
#: from one that was refused. vault-ask rebuilds its whole index on start and
#: stalls its event loop for minutes — answering 200 in its own log while every
#: probe here times out. Calling that "unhealthy" in red, every time it
#: restarts, is how a page teaches you to scroll past red.
def health_verdict(app: dict[str, Any]) -> tuple[str, str] | None:
    """(tone, description), or None when the app is fine or has no endpoint."""
    health = app.get("health") or {}
    if not health.get("probed") or health.get("ok"):
        return None
    running = (app.get("container") or {}).get("state") == "running"
    error = str(health.get("error") or "")
    if running and "Timeout" in error:
        return ("warn", "not responding — busy or wedged, container is up")
    if health.get("failing_checks"):
        return ("bad", "reports " + ", ".join(health["failing_checks"]) + " failing")
    return ("bad", f"unhealthy — {error or 'check failed'}")


def _feed_alerts(extra: dict[str, Any]) -> list[tuple[str, str]]:
    """Feeds that are actually broken, not ones that had a bad afternoon.

    The last run's `feeds_failed` is a poor alert: the run that reported 8 of 23
    took twenty minutes where a healthy one takes eighty-five seconds, and the
    very next poll had zero failures with every feed's `consecutive_failures`
    still at 0. That was the network, not the feeds — and a dashboard that
    cannot tell the two apart teaches you to ignore it.

    So the alert keys off the per-podcast state CouchDB actually keeps:
    `consecutive_failures`, and `circuit_open` once the app has given up on a
    feed. A single bad poll is reported as context, never as a problem.
    """
    alerts: list[tuple[str, str]] = []
    feeds = (extra.get("status") or {}).get("feeds") or []
    if isinstance(feeds, list):
        broken = [f for f in feeds if f.get("circuit_open")]
        failing = [f for f in feeds if (f.get("consecutive_failures") or 0) >= 3]
        if broken:
            names = ", ".join(sorted(f.get("slug", "?") for f in broken)[:4])
            alerts.append(("bad", f"podcast-digest: {len(broken)} feed(s) given up on — {names}"))
        for f in sorted(failing, key=lambda x: x.get("slug", ""))[:4]:
            if f.get("circuit_open"):
                continue
            alerts.append(
                ("warn", f"podcast-digest: {f.get('slug')} has failed "
                         f"{f['consecutive_failures']} polls in a row")
            )

    ing = ((extra.get("runs") or {}).get("jobs") or {}).get("ingest", {}).get("summary", {})
    failed, polled = ing.get("feeds_failed"), ing.get("feeds_polled")
    if failed and not alerts:
        # Context, not an alarm: nothing is persistently failing, so this was a
        # single rough poll and the next one will most likely be clean.
        alerts.append(
            ("info", f"podcast-digest: {failed} of {polled} feeds timed out on one poll "
                     "(no feed is persistently failing)")
        )
    return alerts


def _vault_health_alerts(vh: dict[str, Any]) -> list[tuple[str, str]]:
    """`vault-doctor.py`'s findings, translated into the dashboard's own tones.

    Stubs and exact-duplicate frontmatter keys are self-healing — the same
    script fixes both on its own nightly run, so seeing one here only ever
    means "since the last run," not "stuck." Everything else it reports is
    reported because nothing automated should guess at it (see
    `homelab/vault-doctor.py`'s own docstring) — those stay a `warn` until a
    person looks, however long that takes.
    """
    if vh.get("error"):
        return [("warn", f"vault-doctor: {vh['error']}")]

    out: list[tuple[str, str]] = []
    if vh.get("stubs"):
        out.append(
            ("warn", f"vault: {len(vh['stubs'])} empty stub note(s) — "
                     "cleared by tonight's vault-doctor run")
        )
    exact = [d for d in vh.get("duplicate_key_notes") or [] if d.get("type") == "exact-dup"]
    conflict = [d for d in vh.get("duplicate_key_notes") or [] if d.get("type") == "value-conflict"]
    if exact:
        out.append(
            ("warn", f"vault: {len(exact)} note(s) with a duplicate frontmatter line — "
                     "cleared by tonight's vault-doctor run")
        )
    if conflict:
        names = ", ".join(sorted(d["path"] for d in conflict)[:4])
        out.append(("warn", f"vault: {len(conflict)} note(s) with conflicting frontmatter "
                             f"values, needs a human — {names}"))
    if vh.get("human_owned_stubs"):
        out.append(
            ("warn", f"vault: {len(vh['human_owned_stubs'])} empty note(s) in a "
                     "human-owned folder (10 raw/), never auto-fixed")
        )
    if vh.get("near_duplicate_groups"):
        groups = ", ".join("/".join(g) for g in vh["near_duplicate_groups"][:4])
        out.append(
            ("warn", f"vault: {len(vh['near_duplicate_groups'])} likely-duplicate topic "
                     f"page group(s), needs a human to merge — {groups}")
        )
    return out


def _attention(fast: dict[str, Any], slow: dict[str, Any]) -> list[tuple[str, str]]:
    """The things actually worth acting on, worst first.

    A dashboard whose green rows outnumber its real problems buries them, so
    this list exists to be the first thing read — and to be empty most days.
    """
    out: list[tuple[str, str]] = []
    for name, a in sorted(fast.get("apps", {}).items()):
        box = a.get("container") or {}
        if verdict := health_verdict(a):
            tone, description = verdict
            out.append((tone, f"{name} {description}"))
        if box.get("state") not in ("running", None):
            out.append(("bad", f"{name} container is {box.get('state')}"))
        if (a.get("config") or {}).get("state") == "drifted":
            out.append(("bad", f"{name}: config.yaml on the NAS differs from the repo"))
        vdb = a.get("vault_db") or {}
        if vdb.get("state") == "wrong":
            found = ", ".join(f"{k}={v}" for k, v in (vdb.get("found") or {}).items())
            out.append(
                ("bad", f"{name} is writing to the wrong vault database — "
                        f"expected {vdb.get('expected')}, has {found}")
            )
        elif vdb.get("state") == "unknown":
            out.append(("warn", f"{name}: could not confirm which vault database it writes to"))

    out += _feed_alerts((fast.get("apps", {}).get("podcast-digest") or {}).get("extra", {}))

    vd = (fast.get("apps", {}).get("intake-digest") or {}).get("extra", {}).get("metrics", {})
    failed_jobs = (vd.get("jobs") or {}).get("failed") or 0
    total, written = vd.get("videos_total"), (vd.get("write_stage") or {}).get("done")
    unwritten = (total - written) if isinstance(total, int) and isinstance(written, int) else None
    if unwritten:
        out.append(("bad", f"intake-digest: {unwritten} video(s) never got a note"))
    elif failed_jobs:
        # A failed *attempt* on a video that is written is history, not a
        # problem: the one on record is a YouTube 429 on the caption fetch,
        # after which the retry succeeded and the note landed. Counting it as an
        # open failure means the row never clears.
        out.append(
            ("info", f"intake-digest: {failed_jobs} failed attempt(s), all videos written")
        )
    if vd.get("pending_asr"):
        out.append(("info", f"intake-digest: {vd['pending_asr']} waiting on transcription"))

    for db, row in (fast.get("backups", {}).get("databases") or {}).items():
        if row.get("stale"):
            out.append(("bad", f"backup of {db} is {row['age_hours']:.0f} h old"))
    out += _offsite_alerts(fast.get("backups", {}).get("offsite"))
    out += _credit_alerts(fast.get("credits"))
    orphans = fast.get("backups", {}).get("orphaned") or []
    if orphans:
        names = ", ".join(o["database"] for o in orphans)
        out.append(("warn", f"backup dumps outside rotation: {names} — never refreshed, never aged out"))

    for db, row in (fast.get("vault", {}).get("databases") or {}).items():
        if row.get("conflicts"):
            out.append(("bad", f"{db}: {row['conflicts']} document conflict(s)"))
        if row.get("duplicate_suffixed"):
            out.append(
                ("warn", f"{db}: {row['duplicate_suffixed']} duplicate notes beside their original")
            )

    out += _vault_health_alerts(fast.get("vault_health") or {})

    for name, t in sorted((slow.get("tests") or {}).items()):
        if t.get("ran") and not t.get("ok"):
            detail = (
                f"{t['failed']} test(s) failing"
                if t.get("failed")
                else t.get("reason") or "suite did not pass"
            )
            out.append(("bad", f"{name}: {detail}"))

    order = {"bad": 0, "warn": 1, "info": 2}
    return sorted(out, key=lambda x: order.get(x[0], 3))


def _ts(section: dict[str, Any], kind: str) -> str:
    """Attributes that let AGE_JS recompute an age in the browser.

    The ages in this page are computed when it is rendered. Served as a static
    file that is the moment of the last collector run, so without this a page
    opened tomorrow would still say "12 min ago" — a stale page that looks fresh,
    which is the one failure this dashboard exists to prevent.
    """
    iso = section.get("collected_at")
    if not iso:
        return ""
    return f' data-ts="{e(iso)}" data-stale-min="{STALE_MINUTES[kind]}"'


def render_body(snapshot: dict[str, Any]) -> tuple[str, str]:
    """(verdict, body html) — the part a hosting page wraps in its own chrome."""
    fast = snapshot.get("fast") or {}
    slow = snapshot.get("slow") or {}
    fast_mins, fast_age = _age(fast.get("collected_at"))
    slow_mins, slow_age = _age(slow.get("collected_at"))
    fast_stale = fast_mins > STALE_MINUTES["fast"]
    slow_stale = slow_mins > STALE_MINUTES["slow"]
    deploy = {"collected_at": fast.get("deploy_collected_at")}
    deploy_mins, deploy_age = _age(deploy["collected_at"])
    deploy_stale = deploy_mins > STALE_MINUTES["deploy"]

    apps = fast.get("apps", {})
    healthy = sum(
        1
        for a in apps.values()
        if (a.get("health") or {}).get("ok") or not (a.get("health") or {}).get("probed")
    )
    running = sum(1 for a in apps.values() if (a.get("container") or {}).get("state") == "running")
    attention = _attention(fast, slow)

    tests = slow.get("tests") or {}
    passed = sum(t.get("passed") or 0 for t in tests.values() if t.get("ran"))
    failed = sum(t.get("failed") or 0 for t in tests.values() if t.get("ran"))
    pkgs = sum((p.get("count") or 0) for p in (slow.get("packages") or {}).values())
    code_by_repo = slow.get("code") or {}
    total_code = sum(c.get("code") or 0 for c in code_by_repo.values() if c.get("counted"))
    total_docs = sum(c.get("docs") or 0 for c in code_by_repo.values() if c.get("counted"))

    # `info` lines are context, so a page carrying only those still reads as
    # good — otherwise every transient blip permanently downgrades the verdict.
    actionable = [t for t, _ in attention if t in ("bad", "warn")]
    verdict = "bad" if "bad" in actionable else ("warn" if actionable else "good")
    verdict_text = {
        "good": "Everything is where it should be",
        "warn": "Running, with things worth a look",
        "bad": "Something needs attention",
    }[verdict]

    att_html = "\n".join(
        f'<li class="{t}"><span class="dot"></span>{e(m)}</li>' for t, m in attention
    ) or '<li class="good"><span class="dot"></span>Nothing outstanding.</li>'
    if not actionable and attention:
        att_html = ('<li class="good"><span class="dot"></span>Nothing needs action.</li>\n'
                    + att_html)

    offsite_rows = _offsite_rows(fast) or '<tr><td colspan="3" class="none">no check results</td></tr>'

    credit_rows = _credit_rows(fast) or '<tr><td colspan="3" class="none">no balances read yet</td></tr>'

    vault_rows = _vault_rows(fast) or '<tr><td colspan="6" class="none">vault not reachable</td></tr>'

    test_rows = []
    for name in sorted(set(tests) | set(slow.get("packages") or {}) | set(code_by_repo)):
        t = tests.get(name, {})
        p = (slow.get("packages") or {}).get(name, {})
        if t.get("ran"):
            if t.get("passed") is None:
                label = t.get("reason") or "no result"
            else:
                label = f"{t['passed']} passed" + (f", {t['failed']} failed" if t.get("failed") else "")
            cell = _chip(label, "good" if t.get("ok") else "bad")
            dur = f"<small>{t.get('duration_s')}s</small>"
        else:
            cell, dur = _chip(t.get("reason") or "not run", "muted"), ""
        pkg = (
            _chip(f"{p['count']} outdated", "warn" if p.get("count") else "good")
            if p.get("checked")
            else _chip("—", "muted")
        )
        c = code_by_repo.get(name) or {}
        if c.get("counted"):
            top = sorted((c.get("by_language") or {}).items(), key=lambda kv: -kv[1])[:2]
            langs = " · ".join(f"{lang} {n:,}" for lang, n in top)
            code_cell = f"{c['code']:,}<small>{e(langs)}</small>"
        else:
            code_cell = '<span class="none">—</span>'
        test_rows.append(
            f'<tr><th scope="row">{e(name)}</th><td>{code_cell}</td>'
            f"<td>{cell}{dur}</td><td>{pkg}</td></tr>"
        )

    return verdict, f"""<div class="wrap">
<header>
  <div>
    <p class="eyebrow">Homelab · {len(apps)} applications</p>
    <h1><span class="mark {verdict}">●</span> {e(verdict_text)}</h1>
  </div>
  <div class="freshness">
    <div class="{'stale' if fast_stale else ''}"><span>live signals</span><b{_ts(fast, 'fast')}>{e(fast_age)}</b></div>
    <div class="{'stale' if deploy_stale else ''}"><span>container &amp; deploy checks</span><b{_ts(deploy, 'deploy')}>{e(deploy_age)}</b></div>
    <div class="{'stale' if slow_stale else ''}"><span>source scan</span><b{_ts(slow, 'slow')}>{e(slow_age)}</b></div>
    <div><span>healthy / running</span><b>{healthy}/{len(apps)} · {running}/{len(apps)}</b></div>
    <div><span>tests</span><b>{passed:,} pass{f' · {failed} fail' if failed else ''}</b></div>
    <div><span>lines of code</span><b>{total_code:,}</b></div>
  </div>
</header>

<section>
  <h2>Worth attention</h2>
  <ul class="attention">
{att_html}
  </ul>
</section>

<section class="scroll">
  <h2>AI credits <em{_ts(fast, 'fast')}>{e(fast_age)}</em></h2>
  <table>
    <thead><tr><th>service</th><th>balance</th><th>detail</th></tr></thead>
    <tbody>
{credit_rows}
    </tbody>
  </table>
</section>

<section class="scroll">
  <h2>Vault <em{_ts(fast, 'fast')}>{e(fast_age)}</em></h2>
  <table>
    <thead><tr><th>database</th><th>live notes</th><th>conflicts</th><th>duplicates</th><th>last backup</th><th>backup size</th></tr></thead>
    <tbody>
{vault_rows}
    </tbody>
  </table>
</section>

<section class="scroll">
  <h2>Backup health <em{_ts(fast, 'fast')}>{e(fast_age)}</em></h2>
  <table>
    <thead><tr><th>check</th><th>result</th><th>detail</th></tr></thead>
    <tbody>
{offsite_rows}
    </tbody>
  </table>
</section>

<section class="scroll">
  <h2>Applications <em{_ts(fast, 'fast')}>{e(fast_age)}</em></h2>
  <table>
    <thead><tr><th>app</th><th>health</th><th>container</th><th>deployed code</th><th>repo</th></tr></thead>
    <tbody>
{_app_rows(fast)}
    </tbody>
  </table>
</section>

<section class="scroll">
  <h2>Source, tests and dependencies <em>{e(slow_age)}{' — stale' if slow_stale else ''}</em></h2>
  <table>
    <thead><tr><th>repo</th><th>lines of code</th><th>suite</th><th>packages</th></tr></thead>
    <tbody>
{chr(10).join(test_rows) or '<tr><td colspan="4" class="none">no slow run recorded yet</td></tr>'}
    </tbody>
  </table>
</section>

<footer>
  Collected on the Mac by <code>homelab/status</code> — the only vantage point that sees both
  the running containers and the source they were built from. Live signals refresh every
  30&nbsp;minutes; tests and package checks run daily and are cached, so each carries its own
  timestamp above. <strong>An age shown in red means the collector has not run, not that the
  value is bad.</strong> Package counts are outdated versions inside the images running on the server (pip, setuptools and wheel excluded), not vulnerabilities.
  Line counts come from <code>git ls-files</code>, so they are what is committed — no
  dependencies, no lockfiles, no build output — and exclude {total_docs:,} lines of Markdown
  counted separately. <code>deploy.lib.sh</code> is vendored byte-identically into every
  repo, so its ~500 lines are counted once per repo rather than deduplicated.
</footer>
</div>
"""


STYLE = """:root{
  --paper:#f5f7f8;--panel:#fff;--panel-2:#eef3f5;--ink:#14202a;--ink-2:#4a5c6a;--ink-3:#7b8d99;
  --line:#d3dde3;--accent:#1f7a6d;
  --good:#1f7a4d;--good-bg:#e6f4ec;--warn:#a2701a;--warn-bg:#fbf1dd;--bad:#b23a2f;--bad-bg:#fbeae8;
  --muted:#6b7d89;--muted-bg:#edf1f3;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --paper:#0d1519;--panel:#131f26;--panel-2:#182731;--ink:#e6eef2;--ink-2:#93a7b3;--ink-3:#6d8290;
  --line:#24343d;--accent:#4fc0ae;
  --good:#5cc98d;--good-bg:#12291d;--warn:#e0b055;--warn-bg:#2b2412;--bad:#f08a7d;--bad-bg:#2e1a18;
  --muted:#8ea2ae;--muted-bg:#1b2831;
}}
:root[data-theme="dark"]{
  --paper:#0d1519;--panel:#131f26;--panel-2:#182731;--ink:#e6eef2;--ink-2:#93a7b3;--ink-3:#6d8290;
  --line:#24343d;--accent:#4fc0ae;
  --good:#5cc98d;--good-bg:#12291d;--warn:#e0b055;--warn-bg:#2b2412;--bad:#f08a7d;--bad-bg:#2e1a18;
  --muted:#8ea2ae;--muted-bg:#1b2831;
}
body{background:var(--paper);color:var(--ink);font-family:"IBM Plex Sans",system-ui,sans-serif;-webkit-font-smoothing:antialiased;}
.wrap{max-width:1180px;margin:0 auto;padding:26px 26px 40px;display:flex;flex-direction:column;gap:20px;}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:20px;flex-wrap:wrap;}
.eyebrow{font-family:"IBM Plex Mono",monospace;font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:var(--ink-3);margin:0 0 6px;}
h1{margin:0;font-size:27px;font-weight:600;letter-spacing:-.015em;text-wrap:balance;}
h1 .mark.good{color:var(--good);} h1 .mark.warn{color:var(--warn);} h1 .mark.bad{color:var(--bad);}
.freshness{display:flex;gap:18px;font-family:"IBM Plex Mono",monospace;font-size:11px;color:var(--ink-3);}
.freshness b{display:block;font-size:15px;font-family:"IBM Plex Sans";font-weight:600;color:var(--ink);margin-top:3px;}
.freshness .stale b{color:var(--bad);}
section{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px 18px;}
h2{margin:0 0 12px;font-family:"IBM Plex Mono",monospace;font-size:10.5px;font-weight:600;letter-spacing:.16em;text-transform:uppercase;color:var(--ink-3);display:flex;justify-content:space-between;}
h2 em{font-style:normal;text-transform:none;letter-spacing:.03em;}
ul.attention{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:9px;}
ul.attention li{display:flex;align-items:baseline;gap:10px;font-size:14px;color:var(--ink-2);}
ul.attention .dot{width:8px;height:8px;border-radius:50%;flex:none;transform:translateY(-1px);}
li.bad .dot{background:var(--bad);} li.warn .dot{background:var(--warn);}
li.good .dot{background:var(--good);} li.info .dot{background:var(--muted);}
li.info{color:var(--ink-3);}
li.bad{color:var(--ink);font-weight:500;}
.tables{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:20px;}
table{width:100%;border-collapse:collapse;font-size:13.5px;}
th,td{text-align:left;padding:8px 10px 8px 0;border-bottom:1px solid var(--line);vertical-align:top;}
tr:last-child th,tr:last-child td{border-bottom:none;}
thead th{font-family:"IBM Plex Mono",monospace;font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--ink-3);font-weight:600;}
tbody th{font-weight:600;font-family:"IBM Plex Mono",monospace;font-size:12.5px;white-space:nowrap;}
small{display:block;color:var(--ink-3);font-size:11px;margin-top:3px;font-family:"IBM Plex Mono",monospace;}
td{font-variant-numeric:tabular-nums;}
.chip{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11.5px;font-weight:500;white-space:nowrap;}
.chip.good{background:var(--good-bg);color:var(--good);}
.chip.warn{background:var(--warn-bg);color:var(--warn);}
.chip.bad{background:var(--bad-bg);color:var(--bad);}
.chip.muted{background:var(--muted-bg);color:var(--muted);}
.flags{line-height:2;} .none{color:var(--ink-3);}
.scroll{overflow-x:auto;}
footer{color:var(--ink-3);font-size:12px;line-height:1.6;}
footer code{font-family:"IBM Plex Mono",monospace;color:var(--ink-2);}
"""

#: Re-ages every [data-ts] element against the viewer's clock.
AGE_JS = """
(function(){
  function human(m){
    if(m<1)return"just now"; if(m<90)return Math.floor(m)+" min ago";
    if(m<60*36)return Math.floor(m/60)+" h ago"; return Math.floor(m/1440)+" d ago";
  }
  function tick(){
    var now=Date.now();
    document.querySelectorAll("[data-ts]").forEach(function(el){
      var t=Date.parse(el.getAttribute("data-ts")); if(isNaN(t))return;
      var m=(now-t)/60000, stale=m>+el.getAttribute("data-stale-min");
      el.textContent=human(m);
      if(el.tagName==="B")el.parentNode.classList.toggle("stale",stale);
    });
  }
  tick(); setInterval(tick,60000);
})();
"""

FONTS = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600'
    '&family=IBM+Plex+Sans:wght@400;500;600&display=swap">'
)


def render(snapshot: dict[str, Any]) -> str:
    _, body = render_body(snapshot)
    return (
        f"<title>Homelab Status</title>\n{FONTS}\n<style>\n{STYLE}</style>\n"
        f"{body}\n<script>{AGE_JS}</script>\n"
    )




def main() -> int:
    import argparse

    from collect import SNAPSHOT, load

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-o", "--out", default=str(SNAPSHOT.parent / "status.html"))
    args = ap.parse_args()
    snap = load()
    if not snap:
        print(f"no snapshot in {SNAPSHOT.parent} — run ./status.sh first")
        return 1
    from pathlib import Path

    Path(args.out).write_text(render(snap), encoding="utf-8")
    print(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
