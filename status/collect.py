"""Gather the homelab's state into one JSON snapshot.

Three tiers, split by where the information exists:

* ``--live`` (seconds, runs ON THE NAS in the homelab-jobs container) — health
  probes, queue depths, backup age, vault counts and vault health. Everything
  that needs only the network, so it keeps running when the Mac is shut.
* ``--fast`` (seconds, runs ON THE DEPLOY SERVER from a systemd timer, with
  ``HOMELAB_LOCAL=1``) — container state, the commit each image was built from
  versus the repo's, shipped-config drift, vault destination. What it needs to
  know about the source it reads from ``source.json``.
* ``--source`` (a second, runs on the Mac) — each repo's HEAD, recent history,
  uncommitted work and config hash, which exist only there.
* ``--slow`` (minutes, Mac) — test suites, outdated packages, line counts.

Each tier writes its own file and the reader merges them, so no run can
overwrite another's results. Every section carries its own ``collected_at`` for
the same reason: a page that cannot tell
"healthy" from "not checked since Tuesday" is worse than no page, because it
converts an unknown into a reassurance.

Nothing here raises on a failing probe. One unreachable app degrades its own row
and the run still exits 0 — a collector that aborts on the first problem is
useless on exactly the day it is needed.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import contextlib
import hashlib
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import registry
from registry import APPS, App

STATUS_DIR = Path(os.environ.get("HOMELAB_STATUS_DIR", Path.home() / ".homelab" / "status"))
#: One file per tier, deliberately. A single snapshot.json meant every run did
#: read-modify-write over the whole document, so a slow run — minutes of test
#: suites — would load, work, and then save its stale copy of `fast` over
#: whatever the 30-minute collector had written meanwhile. The reverse lost the
#: test results just as easily, and did: the first `--slow` run's output was
#: gone within a minute. Separate files cannot race; the reader merges them.
FAST_FILE = STATUS_DIR / "fast.json"
SLOW_FILE = STATUS_DIR / "slow.json"
#: What the Mac knows about the source, for a collector that has no repos.
SOURCE_FILE = STATUS_DIR / "source.json"
#: Set on the deploy server: run docker here instead of over ssh.
LOCAL = os.environ.get("HOMELAB_LOCAL") == "1"
HISTORY_DEPTH = 300
#: Written by the NAS; on the Mac this is a copy pulled by `--pull`.
LIVE_FILE = STATUS_DIR / "live.json"
#: What the nightly vault-doctor pass found. Scanning the vault parses all of it
#: (~170 MB resident even paged), so the live tier reads this rather than
#: scanning every 30 minutes.
VAULT_HEALTH_FILE = Path(os.environ.get("HOMELAB_VAULT_HEALTH_FILE", STATUS_DIR / "vault-health.json"))
VAULT_HEALTH_STALE_HOURS = 36
#: Where `--pull` finds the NAS side's output.
JOBS_ENV = Path(__file__).resolve().parent.parent / "nas-jobs" / ".deploy.env"
SNAPSHOT = FAST_FILE  # what --print and the renderer report as the source

#: Health probes. Generous on purpose: vault-ask re-ingests the whole vault when
#: it changes and its event loop stalls for tens of seconds — it answered 200 in
#: its own log while a 6 s probe here recorded it as unhealthy. A timeout should
#: mean "not answering", not "busy".
HTTP_TIMEOUT = 20
SSH_TIMEOUT = 25
#: Per-suite ceiling. The slowest real suite is podcast-digest at ~90 s, so this
#: is generous — it exists to bound a *hung* suite, not a slow one, and
#: family_calendar's intermittently hangs.
TEST_TIMEOUT = 240
BACKUP_DIR = Path(os.environ.get("VAULT_BACKUP_DIR", Path.home() / "Backups" / "vault-couchdb"))
#: A backup older than this is called out. The job runs daily at 03:30.
BACKUP_STALE_HOURS = 30


def now() -> str:
    return datetime.now(UTC).isoformat()


#: launchd starts jobs with a bare PATH (/usr/bin:/bin:...), so tools installed by
#: Homebrew (ffmpeg, node) are missing and a suite that passes in a shell fails
#: here. Storyteller's voice tests showed it as "14 tests failing" every night.
_TOOL_PATH = "/opt/homebrew/bin:/usr/local/bin"


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([env.get("PATH", ""), _TOOL_PATH]).strip(os.pathsep)
    return env


def _run(cmd: list[str], *, cwd: Path | None = None, timeout: int = 30) -> tuple[int, str]:
    """Run a command, never raise. Returns (returncode, combined output).

    Output goes to a temp file rather than a pipe, and stdin is closed. Both
    matter, and the first is not obvious:

    `capture_output=True` waits for EOF on the pipe, and EOF needs *every*
    process holding that file descriptor to exit — not just the one we started.
    family_calendar's suite leaves a child alive, so it finished in 2.9 s from a
    shell and hung until the 600 s timeout here, reported as a failing suite.
    A file has no such handshake: the child exits, we read what is there.
    """
    try:
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as sink:
            # start_new_session puts the child in its own process group, so a
            # timeout can kill the whole tree. Without it, `run` kills only the
            # process it started and any grandchildren keep running — which is
            # how a hung test suite survives its own timeout and then wedges the
            # next run, making a one-off hang look permanent.
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                stdout=sink,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=_env(),
                start_new_session=True,
            )
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                proc.wait(timeout=10)
                rc = 124
            sink.seek(0)
            return rc, sink.read()
    except OSError as exc:
        return 124, f"{type(exc).__name__}: {exc}"


def _get_json(
    url: str, *, key: str | None = None, host_header: str | None = None
) -> tuple[Any | None, str | None]:
    """GET a JSON endpoint. Returns (payload, error) — exactly one is set.

    `host_header` is set for apps reached only through Traefik: the URL's own
    host is Traefik's qnet address, and the app's real hostname goes in the
    `Host:` header instead so Traefik's Host-based routing picks the right
    app. `urllib`/`http.client` send whatever `Host` header is explicitly
    given rather than deriving one from the URL, so this is enough — no
    lower-level socket work needed.
    """
    headers = {"X-API-Key": key} if key else {}
    if host_header:
        headers["Host"] = host_header
        headers[registry.PROBE_HEADER[0]] = registry.PROBE_HEADER[1]
    req = urllib.request.Request(url, headers=headers)
    err = "unknown"
    # One retry for connection-level failures only. The macvlan LAN-IP targets
    # (homelab-auth, intake-digest) are reached from a bridge container through
    # the host, and the first connection after an idle spell can fail while an
    # immediate second one succeeds; an HTTP error status is a real answer and
    # is never retried.
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
                body = r.read().decode()
                # A 200 with an empty body is a bare liveness ping, not a parse
                # failure — homelab-auth's /healthz is exactly this.
                return (json.loads(body) if body.strip() else {}), None
        except urllib.error.HTTPError as exc:
            return None, f"HTTP {exc.code}"
        except urllib.error.URLError as exc:
            err = f"URLError: {exc.reason}"[:80]
        except Exception as exc:  # noqa: BLE001 - any failure is just an unhealthy row
            err = type(exc).__name__
        if attempt == 1:
            time.sleep(1.5)
    return None, err


# ── fast signals ─────────────────────────────────────────────────────────────


def probe_health(app: App) -> dict[str, Any]:
    """The app's own health endpoint, kept raw as well as normalised.

    The shapes genuinely differ — podcast-digest reports `{status, couchdb,
    scheduler}`, intake-digest `{status, checks{...}, asr_worker}` — so the raw
    body is kept and `ok` is derived. Inventing a common schema would throw away
    the per-app detail that makes a failure diagnosable.
    """
    url = registry.base_url(app)
    if not url:
        return {"probed": False, "reason": "no HTTP surface — container state is the signal"}
    key = registry.app_env(app).get(app.auth_var) if app.auth_var else None
    body, err = _get_json(url + app.health, key=key, host_header=registry.probe_host(app))
    if err:
        return {"probed": True, "ok": False, "error": err}
    body = body or {}
    status = str(body.get("status", "")).lower()
    checks = body.get("checks") or {}
    bad = [k for k, v in checks.items() if str(v).lower() not in ("ok", "true", "healthy")]
    # Five apps, five vocabularies: "ok", "success", family-calendar's bare
    # {"ok": true} with no status field at all, and homelab-auth's bare 200
    # with no body at all — its whole health contract, straight from its own
    # README ("always 200 if the process is up"). A 2xx with nothing to
    # disagree with counts as healthy; a body that says something wrong
    # (a status field or explicit failing check) still overrides that.
    healthy = not body or status in ("ok", "healthy", "up", "success") or body.get("ok") is True
    return {
        "probed": True,
        "ok": healthy and not bad,
        "status": status or None,
        "failing_checks": bad,
        "raw": body,
    }


def probe_extra(app: App) -> dict[str, Any]:
    """The richer endpoints: queue depths, job results, spend."""
    url = registry.extra_base_url(app)
    if not url or not app.extra:
        return {}
    key = registry.app_env(app).get(app.auth_var) if app.auth_var else None
    out: dict[str, Any] = {}
    for label, path in app.extra.items():
        body, err = _get_json(url + path, key=key, host_header=registry.probe_host(app))
        out[label] = body if err is None else {"error": err}
    return out


def _remote(host: str, port: str, script: str, *options: str) -> list[str]:
    """argv that runs `script` on the deploy server — here, if this is it."""
    if LOCAL:
        return ["sh", "-c", script]
    return ["ssh", "-p", port, "-o", "BatchMode=yes", *options, host, script]


def containers(host: str, port: str, docker: str) -> dict[str, Any]:
    """Every container on the NAS in one ssh round trip.

    One call rather than per-app: ssh setup dominates, and the whole table is
    cheaper to fetch than three of its rows.
    """
    # `|`, not `\t`: docker *inspect*'s Go template emits a literal backslash-t
    # rather than a tab (docker `ps --format` does interpret it, which is the
    # trap). No image name, id or status contains a pipe.
    fmt = (
        "{{.Name}}|{{.State.Status}}|{{.State.StartedAt}}|{{.RestartCount}}"
        "|{{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}"
        "|{{.Config.Image}}|{{.Image}}"
    )
    rc, out = _run(
        _remote(
            host, port, f"{docker} inspect --format '{fmt}' $({docker} ps -aq)",
            "-o", f"ConnectTimeout={HTTP_TIMEOUT}",
        ),
        timeout=SSH_TIMEOUT,
    )
    if rc != 0:
        return {"error": out.strip()[:200] or f"ssh exit {rc}"}
    found: dict[str, Any] = {}
    for line in out.splitlines():
        parts = line.strip().lstrip("/").split("|")
        if len(parts) < 7:
            continue
        name, state, started, restarts, health, image, image_id = parts[:7]
        found[name.lstrip("/")] = {
            "state": state,
            "started_at": started,
            "restarts": int(restarts) if restarts.isdigit() else None,
            "health": None if health == "-" else health,
            "image": image,
            "image_id": image_id,
        }
    return found


def image_labels(host: str, port: str, docker: str, tags: list[str]) -> dict[str, dict[str, str]]:
    """The build labels nas_build_labels stamped, per image tag."""
    if not tags:
        return {}
    script = "; ".join(
        f"printf '%s|' '{t}'; {docker} image inspect '{t}' "
        f"--format '{{{{json .Config.Labels}}}}' 2>/dev/null || echo null"
        for t in tags
    )
    rc, out = _run(_remote(host, port, script), timeout=SSH_TIMEOUT)
    if rc != 0:
        return {}
    labels: dict[str, dict[str, str]] = {}
    for line in out.splitlines():
        tag, _, raw = line.partition("|")
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            labels[tag.strip()] = parsed
    return labels


#: Env names the apps use for "which vault database". They do not agree, and
#: asking them to would be a bigger change than reading all three.
_VAULT_DB_VARS = ("VAULT_DB", "PODAGENT_VAULT__DB", "INTAKE_VAULT__DB", "VIDEODIGEST_VAULT__DB", "COUCHDB_DB")


def vault_db_check(
    app: App, env_lines: list[str], config_db: str | None = None
) -> dict[str, Any] | None:
    """Is this app writing to the database we think it is?

    Worth a check of its own because the failure is invisible from every other
    angle: security-digest kept writing to `tastings` for three days after the
    rename, healthy the whole time, its notes landing in a database no device
    reads any more. Health was green, the container was up, the job succeeded.
    Only the destination was wrong.
    """
    if not app.expect_vault_db:
        return None
    found = {}
    for line in env_lines:
        name, _, value = line.partition("=")
        if name in _VAULT_DB_VARS and value:
            found[name] = value
    if not found and config_db:
        # intake-digest and vault-ask take it from their shipped config.yaml
        # rather than the environment. Same question, different place to look —
        # and leaving them unchecked would put a hole in the one check added
        # because a destination went wrong unnoticed.
        found = {f"{app.shipped_config}:db": config_db}
    if not found:
        return {"state": "unknown", "reason": "no vault database setting found"}
    wrong = {k: v for k, v in found.items() if v != app.expect_vault_db}
    if wrong:
        return {"state": "wrong", "expected": app.expect_vault_db, "found": wrong}
    return {"state": "ok", "database": app.expect_vault_db}


def container_envs(host: str, port: str, docker: str, names: list[str]) -> dict[str, list[str]]:
    """Each container's environment, for the vault-destination check.

    Only the variables that name a database are kept — nothing here should be
    holding a container's secrets in a file that gets rendered to a page.
    """
    if not names:
        return {}
    script = "; ".join(
        f"printf '%s|' '{n}'; {docker} inspect '{n}' "
        f"--format '{{{{join .Config.Env \",\"}}}}' 2>/dev/null || echo ''"
        for n in names
    )
    rc, out = _run(_remote(host, port, script), timeout=SSH_TIMEOUT)
    if rc != 0:
        return {}
    envs: dict[str, list[str]] = {}
    for line in out.splitlines():
        name, _, joined = line.partition("|")
        keep = [
            v
            for v in joined.split(",")
            if v.partition("=")[0] in _VAULT_DB_VARS
        ]
        envs[name.strip()] = keep
    return envs


def shipped_config_db(app: App, host: str, port: str) -> str | None:
    """The `db:` line from the config.yaml actually on the NAS."""
    if not (app.shipped_config and app.app_dir):
        return None
    docker = registry.docker_bin(app)
    # The bind-mounted copy where there is one, otherwise the copy inside the
    # container — vault-ask bakes its config into the image, and a check that
    # skipped it would leave exactly the kind of hole this check exists to close.
    probe = (
        f"grep -m1 -E '^[[:space:]]+db:' '{app.app_dir}/{app.shipped_config}' 2>/dev/null"
        f" || {docker} exec '{app.container}' sh -c "
        f"\"grep -m1 -rE '^[[:space:]]+db:' /config/config.yaml /app/config.yaml 2>/dev/null\""
    )
    rc, out = _run(_remote(host, port, probe), timeout=SSH_TIMEOUT)
    # Deliberately not gated on the exit code: grep given two candidate paths
    # exits non-zero when one is missing, even having matched in the other. The
    # output is the answer; the status is noise.
    for line in out.splitlines():
        if "db:" in line:
            value = line.rsplit("db:", 1)[-1].strip().strip('"').strip("'")
            if value:
                return value
    return None


def repo_state(app: App) -> dict[str, Any]:
    """Branch, uncommitted files, unpushed commits, HEAD."""
    path = registry.repo_path(app)
    if not (path / ".git").exists():
        return {"tracked": False}
    rc, head = _run(["git", "rev-parse", "HEAD"], cwd=path)
    _, branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=path)
    _, dirty = _run(["git", "status", "--porcelain"], cwd=path)
    rc_u, unpushed = _run(["git", "log", "@{u}..HEAD", "--oneline"], cwd=path)
    dirty_files = [ln for ln in dirty.splitlines() if ln.strip()]
    return {
        "tracked": True,
        "head": head.strip() if rc == 0 else None,
        "branch": branch.strip(),
        "dirty": len(dirty_files),
        "unpushed": len([ln for ln in unpushed.splitlines() if ln.strip()]) if rc_u == 0 else None,
    }


def deployed_revision(
    app: App,
    container: dict[str, Any],
    labels: dict[str, Any],
    source: dict[str, Any] | None = None,
    stamped_file: str | None = None,
) -> dict[str, Any]:
    """How far the running image is from the repo's HEAD.

    `unknown` is a real and expected answer until each app is next deployed —
    the labels only exist on images built after nas_build_labels landed. Saying
    so is the point; guessing from timestamps is what this replaces.
    """
    repo = source.get("repo", {}) if source is not None else repo_state(app)
    tag = (container or {}).get("image")
    stamped = (labels.get(tag) or {}).get("org.opencontainers.image.revision") or stamped_file
    if not stamped:
        return {"state": "unknown", "reason": "image predates build labels — redeploy to enable"}
    dirty_build = stamped.endswith("-dirty")
    sha = stamped.removesuffix("-dirty")
    head = repo.get("head")
    if not head:
        return {"state": "unknown", "reason": "repo has no HEAD", "deployed": sha[:8]}
    if sha == head:
        return {
            "state": "dirty" if dirty_build else "in-sync",
            "deployed": sha[:8],
            "built_from_dirty_tree": dirty_build,
        }
    if source is not None:
        # Newest first, so a commit's position is how far HEAD has moved past it.
        history = source.get("history") or []
        ahead = history.index(sha) if sha in history else None
        if ahead is not None:
            # Commits that only touch docs, tests or the deploy library cannot
            # change what the image runs; deploying for them would be noise.
            skip = set(source.get("nonruntime") or [])
            runtime = [c for c in history[:ahead] if c not in skip]
            if not runtime:
                return {
                    "state": "dirty" if dirty_build else "in-sync",
                    "deployed": sha[:8],
                    "built_from_dirty_tree": dirty_build,
                    "newer_non_runtime_commits": ahead,
                }
            ahead = len(runtime)
    else:
        rc, out = _run(["git", "rev-list", "--count", f"{sha}..{head}"], cwd=registry.repo_path(app))
        ahead = int(out.strip()) if rc == 0 and out.strip().isdigit() else None
    return {
        "state": "behind",
        "deployed": sha[:8],
        "head": head[:8],
        "commits_ahead": ahead,
        "built_from_dirty_tree": dirty_build,
    }


def read_revision_file(app: App, host: str, port: str) -> str | None:
    """The revision a project's ./deploy recorded beside its shipped source."""
    if not app.revision_file or not app.app_dir:
        return None
    rc, out = _run(_remote(host, port, f"cat '{app.app_dir}/{app.revision_file}'"), timeout=SSH_TIMEOUT)
    value = out.strip().splitlines()[0].strip() if rc == 0 and out.strip() else ""
    return value if re.fullmatch(r"[0-9a-f]{40}(-dirty)?", value) else None


def local_config_head_sha(app: App) -> str | None:
    """sha256 of the shipped config as last committed (not the working copy)."""
    if not app.shipped_config:
        return None
    path = registry.repo_path(app)
    try:
        blob = subprocess.run(["git", "-C", str(path), "show", f"HEAD:{app.shipped_config}"],
                              capture_output=True, timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return hashlib.sha256(blob).hexdigest()


def local_config_sha(app: App) -> str | None:
    """sha256 of the repo's copy of the file a deploy ships, if there is one."""
    if not app.shipped_config:
        return None
    local = registry.repo_path(app) / app.shipped_config
    return hashlib.sha256(local.read_bytes()).hexdigest() if local.exists() else None


def shipped_config_drift(
    app: App, host: str, port: str, source: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """Whether the NAS's config.yaml still matches the repo's.

    Deploy ships this file, so a mismatch means someone edited it in place — a
    change that survives until the next deploy silently reverts it.

    Checked at the bind-mounted host path first, falling back to the copy
    inside the running container — vault-ask bakes config.yaml into the image
    rather than bind-mounting it (same reason `shipped_config_db` has this
    fallback), and skipping that case would silently stop checking the one
    app most likely to drift unnoticed.
    """
    if not app.shipped_config or not app.app_dir:
        return None
    mine = source.get("config_sha") if source is not None else local_config_sha(app)
    if not mine:
        return None
    docker = registry.docker_bin(app)
    probe = (
        f"if [ -r '{app.app_dir}/{app.shipped_config}' ]; then "
        f"sha256sum '{app.app_dir}/{app.shipped_config}' | cut -d' ' -f1; "
        f"else {docker} exec '{app.container}' sh -c "
        f"\"sha256sum /app/{app.shipped_config} 2>/dev/null | cut -d' ' -f1\"; fi"
    )
    rc, out = _run(_remote(host, port, probe), timeout=SSH_TIMEOUT)
    remote = out.strip().splitlines()[0] if rc == 0 and out.strip() else None
    if not remote:
        return {"state": "unknown", "reason": "not readable on the NAS or in the container"}
    if mine == remote:
        return {"state": "in-sync"}
    # The repo's copy differs from the server's. If the server still holds the
    # committed version, nobody edited it there: the change is local and has
    # simply not been deployed yet.
    head = source.get("config_sha_head") if source is not None else local_config_head_sha(app)
    return {"state": "local-change" if remote == head else "drifted"}


def backups() -> dict[str, Any]:
    """Newest dump per database, plus anything left outside rotation.

    Rotation is per database name, so a renamed database orphans its old dumps:
    they are never aged out and never refreshed. That is worth surfacing — a
    stale file sitting in the backup directory reads as a backup.
    """
    if not BACKUP_DIR.exists():
        return {"error": f"{BACKUP_DIR} does not exist"}
    newest: dict[str, dict[str, Any]] = {}
    for f in BACKUP_DIR.glob("*.json.gz"):
        db = f.name.rsplit("-", 1)[0]
        stat = f.stat()
        age_h = (datetime.now(UTC).timestamp() - stat.st_mtime) / 3600
        row = {"file": f.name, "age_hours": round(age_h, 1), "bytes": stat.st_size}
        if db not in newest or stat.st_mtime > newest[db]["_mtime"]:
            newest[db] = {**row, "_mtime": stat.st_mtime}
    live = {"the_brain", "hobby"}
    out: dict[str, Any] = {"databases": {}, "orphaned": []}
    for db, row in newest.items():
        row.pop("_mtime", None)
        if db in live:
            row["stale"] = row["age_hours"] > BACKUP_STALE_HOURS
            out["databases"][db] = row
        else:
            out["orphaned"].append({"database": db, **row})
    return out


def offsite_backups() -> dict[str, Any] | None:
    """What the server's backup-alert last found: are the copies on the NAS?

    The dumps listed by `backups()` are the local ones, which stay fresh while
    nothing leaves the machine. None where the file has never been written.
    """
    path = Path(os.environ.get("HOMELAB_STATUS_DIR", Path.home() / ".homelab" / "status"))
    path = path / "backup-health.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"error": f"unreadable: {type(exc).__name__}"}
    age_h = None
    try:
        checked = datetime.fromisoformat(data["checked_at"])
        age_h = round((datetime.now(UTC) - checked).total_seconds() / 3600, 1)
    except (KeyError, TypeError, ValueError):
        pass
    return {**data, "age_hours": age_h}


def credit_balances() -> dict[str, Any] | None:
    """What the server's credits-check last read: balances of the paid AI services.

    None where the file has never been written.
    """
    path = Path(os.environ.get("HOMELAB_STATUS_DIR", Path.home() / ".homelab" / "status"))
    path = path / "credits-health.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"error": f"unreadable: {type(exc).__name__}"}
    age_h = None
    try:
        checked = datetime.fromisoformat(data["checked_at"])
        age_h = round((datetime.now(UTC) - checked).total_seconds() / 3600, 1)
    except (KeyError, TypeError, ValueError):
        pass
    return {**data, "age_hours": age_h}


#: Folders where a " 2.md" suffix is produced legitimately and is not a
#: duplicate at all — the Obsidian Web Clipper names files this way. Matches
#: clippings-topics' janitor, which reaps everywhere except here.
_SUFFIX_IS_NORMAL = ("10 raw/",)


def vault_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Live-note counts from an `_all_docs?include_docs=true` page.

    **The `deleted` filter is the correctness requirement, not an optimisation.**
    LiveSync does not tombstone a removed note: it keeps a live CouchDB document
    and sets `deleted: true` in the *body*, so `_all_docs` lists deleted notes
    exactly like present ones. `clippings_topics/vault.py::list_prefix` says so
    in as many words, and this function did it wrong anyway — it reported 50
    duplicate notes when 57 of the 58 it found were tombstones the reaper had
    already cleaned, and inflated the document count by about a third.

    Tombstones are reported separately rather than hidden: a third of this vault
    is deleted documents, which is worth seeing once, just not as live notes.
    """
    # Notes only: the database also holds attachments, LiveSync's own settings
    # documents and (hobby: most of it) chunk documents, none of which Obsidian
    # counts as a file in its "N files" line.
    rows = [r for r in rows if r.get("id", "").endswith(".md")]
    live = [r for r in rows if not (r.get("doc") or {}).get("deleted")]
    live_ids = {r.get("id", "") for r in live}
    duplicates = [
        i
        for i in live_ids
        if (m := re.match(r"^(.*) \d+\.md$", i))
        and f"{m.group(1)}.md" in live_ids
        and not i.startswith(_SUFFIX_IS_NORMAL)
    ]
    return {
        "sampled": len(rows),
        "live": len(live),
        "tombstones": len(rows) - len(live),
        "conflicts": sum(1 for r in live if (r.get("doc") or {}).get("_conflicts")),
        "duplicate_suffixed": len(duplicates),
        "duplicates": sorted(duplicates)[:10],
    }


def _note_rows(api: Any, db: str, page: int = 1000) -> list[dict[str, Any]]:
    """Every document row except LiveSync's `h:` chunk documents, paged.

    This used to be one `limit=4000` request, which silently cut the_brain off
    at 4,000 of its 8,041 note documents (3,830 live + 170 deleted shown; the
    truth was 6,506 live + 1,535 deleted, Obsidian's own file count) — and
    conflicts and duplicates were only ever counted over that sample.

    The `h:` chunks are ~51k of the 59k documents and carry the note bodies, so
    they are skipped by key range rather than fetched and discarded: ids sort
    as `…` < `h:` < `h;…`, so two ranges cover everything else.
    """
    import urllib.parse

    ranges = [
        ('', '"h:"', False),  # everything below the chunk range
        ('"h;"', None, True),  # everything above it
    ]
    out: list[dict[str, Any]] = []
    for start, end, inclusive in ranges:
        last: str | None = None
        while True:
            q = f"/{db}/_all_docs?conflicts=true&include_docs=true&limit={page}"
            if last is not None:
                q += f"&startkey={urllib.parse.quote(json.dumps(last))}&skip=1"
            elif start:
                q += f"&startkey={urllib.parse.quote(start)}"
            if end:
                q += f"&endkey={urllib.parse.quote(end)}"
                if not inclusive:
                    q += "&inclusive_end=false"
            rows = (api(q) or {}).get("rows", [])
            out.extend(rows)
            if len(rows) < page:
                break
            last = rows[-1]["id"]
    return out


def vault() -> dict[str, Any]:
    """Document counts and the LiveSync pain signals."""
    env = registry.read_env(Path(__file__).resolve().parent.parent / ".env")
    # The jobs container has no .env file; its credentials are in the environment.
    env.update({k: os.environ[k] for k in ("VAULT_COUCHDB_URL", "VAULT_USER", "VAULT_COUCHDB_PASSWORD") if k in os.environ})
    url, user, pw = (
        env.get("VAULT_COUCHDB_URL"),
        env.get("VAULT_USER"),
        env.get("VAULT_COUCHDB_PASSWORD"),
    )
    if not (url and user and pw):
        return {"error": "vault credentials not configured in homelab/.env"}
    import base64

    auth = base64.b64encode(f"{user}:{pw}".encode()).decode()

    def api(path: str) -> Any | None:
        req = urllib.request.Request(
            url.rstrip("/") + path, headers={"Authorization": f"Basic {auth}"}
        )
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT * 4) as r:
                return json.loads(r.read().decode())
        except Exception:  # noqa: BLE001
            return None

    dbs = api("/_all_dbs") or []
    out: dict[str, Any] = {"databases": {}}
    for db in [d for d in dbs if not d.startswith("_")]:
        info = api(f"/{db}")
        if not info:
            continue
        rows = _note_rows(api, db)
        out["databases"][db] = {
            # `doc_count` is CouchDB's own and counts tombstones as documents,
            # so it is kept as `stored` and never presented as a note count.
            "stored": info.get("doc_count"),
            **vault_stats(rows),
        }
    return out


def vault_health() -> dict[str, Any]:
    """What `vault-doctor.py --check` finds right now — the damage class
    `vault_stats` above doesn't look for: empty stub notes, duplicate
    frontmatter keys, and topic pages that are likely the same entity split
    across two spellings. Shelled out to rather than reimplemented, so this
    reads the one place that logic is defined instead of a second copy of it
    drifting from the first.

    `--json` makes vault-doctor read-only regardless of flags — a dashboard
    collector must never be the thing that mutates the vault it is reporting
    on. Fixing anything found here is still `./vault-doctor.py`'s own job,
    run on its own schedule.
    """
    if VAULT_HEALTH_FILE.is_file():
        try:
            cached = json.loads(VAULT_HEALTH_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"error": f"{VAULT_HEALTH_FILE.name} is unreadable"}
        age_h = (datetime.now(UTC) - datetime.fromisoformat(cached.get("checked_at", "1970-01-01T00:00:00+00:00"))).total_seconds() / 3600
        if age_h > VAULT_HEALTH_STALE_HOURS:
            return {"error": f"the nightly vault-doctor scan is {age_h:.0f} h old — it has stopped running"}
        return cached
    script = Path(__file__).resolve().parent.parent / "vault-doctor.py"
    if not script.is_file():
        return {"error": "vault-doctor.py not found"}
    rc, out = _run([sys.executable, str(script), "--json"], timeout=120)
    if rc != 0:
        return {"error": f"vault-doctor.py exited {rc}: {out[:200]}"}
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {"error": f"vault-doctor.py produced invalid JSON: {out[:200]}"}


# ── slow signals ─────────────────────────────────────────────────────────────

_PYTEST = re.compile(r"(?:(\d+) failed[^\n]*?)?(\d+) passed(?:[^\n]*?(\d+) skipped)?")


#: What each tracked extension counts as. Documentation is counted, but
#: separately: these repos carry a lot of it, so folding it into "code" would
#: flatter the number and dropping it would misrepresent the work.
_LANGUAGES = {
    ".py": "Python", ".sh": "Shell", ".js": "JavaScript", ".html": "HTML",
    ".css": "CSS", ".yaml": "YAML", ".yml": "YAML", ".toml": "TOML",
    ".sql": "SQL", ".swift": "Swift",
}
_DOCS = {".md": "Markdown"}


def code_stats(app: App) -> dict[str, Any]:
    """Lines of tracked source in a repo, by language.

    Counted from `git ls-files`, so .gitignore does the exclusion work for free
    — no venv, no lockfile, no rendered deploy output, no build artefact. What
    is counted is exactly what is committed.
    """
    path = registry.repo_path(app)
    if not (path / ".git").exists():
        return {"counted": False, "reason": "not a git repository"}
    rc, out = _run(["git", "ls-files", "-z"], cwd=path, timeout=60)
    if rc != 0:
        return {"counted": False, "reason": "git ls-files failed"}
    by_language: dict[str, int] = {}
    docs = files = 0
    for name in out.split("\0"):
        if not name:
            continue
        ext = name[name.rfind(".") :] if "." in name else ""
        if lang := _LANGUAGES.get(ext):
            try:
                with (path / name).open("rb") as handle:
                    lines = sum(1 for _ in handle)
            except OSError:
                continue
            by_language[lang] = by_language.get(lang, 0) + lines
            files += 1
        elif ext in _DOCS:
            try:
                with (path / name).open("rb") as handle:
                    docs += sum(1 for _ in handle)
            except OSError:
                continue
    return {
        "counted": True,
        "code": sum(by_language.values()),
        "docs": docs,
        "files": files,
        # Insertion order is not preserved: the snapshot is written with
        # sort_keys=True, which re-sorts this alphabetically. Ordering by size
        # is presentation, so the renderer does it.
        "by_language": by_language,
    }


def run_tests(app: App) -> dict[str, Any]:
    path = registry.repo_path(app)
    pytest = path / (app.venv or "") / "bin" / "pytest" if app.venv else None
    if not app.venv:
        return {"ran": False, "reason": "no test suite of its own"}
    if not pytest or not pytest.exists():
        return {"ran": False, "reason": "no local venv — not run here"}
    started = datetime.now(UTC)
    rc, out = _run([str(pytest), "-q"], cwd=path, timeout=TEST_TIMEOUT)
    m = _PYTEST.search(out)
    result: dict[str, Any] = {
        "ran": True,
        "ok": rc == 0,
        "passed": int(m.group(2)) if m else None,
        "failed": int(m.group(1)) if m and m.group(1) else 0,
        "duration_s": round((datetime.now(UTC) - started).total_seconds(), 1),
        "collected_at": now(),
    }
    if not m:
        # Non-zero with nothing parseable is not "0 failures" — it is a suite
        # that never reported. Saying which is the difference between a row you
        # can act on and one that reads as a phantom failure.
        result["reason"] = "timed out" if rc == 124 else f"pytest exited {rc} with no summary"
    return result


#: Packaging tools that ship inside every Python image; their age says nothing
#: about the app, so they are left out of the count.
_TOOLING = {"pip", "setuptools", "wheel"}
_LATEST: dict[str, str | None] = {}


def _vkey(v: str) -> tuple:
    """Order versions without `packaging` (not installed for the Mac's system
    python): numeric parts first, a pre-release sorts before its release."""
    nums = tuple(int(n) for n in re.findall(r"\d+", v.split("+")[0].split("rc")[0].split("a")[0].split("b")[0]))
    pre = bool(re.search(r"(a|b|rc|dev)\d*$", v))
    return nums + (0,) * (6 - len(nums)), 0 if pre else 1


def _pypi_latest(name: str) -> str | None:
    """Newest stable release on PyPI; None when the project is not there (the
    app's own package) or PyPI did not answer."""
    if name not in _LATEST:
        try:
            with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/json", timeout=15) as r:
                _LATEST[name] = json.load(r)["info"]["version"]
        except Exception:
            _LATEST[name] = None
    return _LATEST[name]


def outdated(app: App) -> dict[str, Any]:
    """Outdated Python packages in the image the app's container runs on the
    server (prod), not in a venv on the Mac. A throwaway container started from
    that exact image lists what is installed (importlib.metadata: the uv-built
    images have no pip); PyPI says what is newest."""
    target = ("local", "") if LOCAL else registry.ssh_target(app)
    if not target:
        return {"checked": False, "error": "no ssh target configured"}
    host, port = target
    docker = registry.docker_bin(app)
    # No quote characters: this goes through ssh and `sh -c '...'`. chr(61) is "=".
    py = ("import importlib.metadata as m;"
          "print(*(d.name+chr(61)*2+d.version for d in m.distributions()),sep=chr(10))")
    script = (
        f"img=$({docker} inspect -f '{{{{.Image}}}}' {app.container}) || exit 3; "
        f"{docker} run --rm --entrypoint sh \"$img\" -c "
        f"'p=$(command -v python || command -v python3) || exit 4; $p -c \"{py}\"'"
    )
    rc, out = _run(_remote(host, port, script, "-o", f"ConnectTimeout={HTTP_TIMEOUT}"), timeout=300)
    if rc != 0:
        why = {3: "container not found", 4: "no python in the image"}.get(rc)
        return {"checked": False, "error": why or out.strip()[-120:] or f"exit {rc}"}
    installed = {}
    for line in out.splitlines():
        name, _, version = line.strip().partition("==")
        if name and version and name.lower() not in _TOOLING:
            installed[name] = version
    if not installed:
        return {"checked": False, "error": "no packages listed"}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        latest = dict(zip(installed, pool.map(_pypi_latest, installed)))
    if not any(latest.values()):
        return {"checked": False, "error": "PyPI not reachable"}
    names = sorted(n for n, v in installed.items() if latest[n] and _vkey(latest[n]) > _vkey(v))
    return {
        "checked": True,
        "source": "deployed image",
        "count": len(names),
        "sample": names[:5],
        "collected_at": now(),
    }


# ── orchestration ────────────────────────────────────────────────────────────


def collect_live() -> dict[str, Any]:
    """The signals that need only the network. Runs on the NAS."""

    def one(app: App) -> tuple[str, dict[str, Any]]:
        return app.name, {"health": probe_health(app), "extra": probe_extra(app)}

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        apps = dict(pool.map(one, APPS))

    return {
        "collected_at": now(),
        "apps": apps,
        "backups": {**backups(), "offsite": offsite_backups()},
        "credits": credit_balances(),
        "vault": vault(),
        "vault_health": vault_health(),
    }


def collect_fast() -> dict[str, Any]:
    """Containers on the deploy server, compared with what is known of the source."""
    first = APPS[0]
    # On the server there are no repos: what is known about the source is what
    # the Mac last sent. `None` means "look at the repo", which is the Mac.
    manifest = _read(SOURCE_FILE) if LOCAL else None
    target = ("local", "") if LOCAL else registry.ssh_target(first)
    host, port = target if target else ("", "22")
    docker = registry.docker_bin(first)
    boxes = containers(host, port, docker) if host else {"error": "no ssh target configured"}
    tags = sorted({c.get("image") for c in boxes.values() if isinstance(c, dict) and c.get("image")})
    labels = image_labels(host, port, docker, tags) if host and tags else {}
    envs = container_envs(host, port, docker, [a.container for a in APPS]) if host else {}

    def one(app: App) -> tuple[str, dict[str, Any]]:
        box = boxes.get(app.container, {}) if isinstance(boxes, dict) else {}
        source = None if manifest is None else (manifest.get("apps") or {}).get(app.name, {})
        return app.name, {
            "container": box or {"state": "absent"},
            "revision": deployed_revision(
                app, box, labels, source, read_revision_file(app, host, port) if host else None
            ),
            "repo": repo_state(app) if source is None else source.get("repo", {"tracked": False}),
            "config": shipped_config_drift(app, host, port, source) if host else None,
            "vault_db": vault_db_check(
                app,
                envs.get(app.container, []),
                shipped_config_db(app, host, port) if host else None,
            ),
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        apps = dict(pool.map(one, APPS))

    out: dict[str, Any] = {"collected_at": now(), "apps": apps}
    if manifest is not None:
        out["source_collected_at"] = manifest.get("collected_at")
    return out


#: Paths that cannot change what a built image does.
_NON_RUNTIME = re.compile(r"(^|/)(deploy\.lib\.sh|LICENSE|\.gitignore)$|\.md$|^(docs|tests)/")


def non_runtime_commits(path: Path, depth: int) -> list[str]:
    """Recent commits whose changed files are all in `_NON_RUNTIME`."""
    rc, out = _run(["git", "log", f"-{depth}", "--format=%x00%H", "--name-only"], cwd=path)
    if rc != 0:
        return []
    found = []
    for block in out.split("\x00")[1:]:
        sha, *files = block.split()
        if files and all(_NON_RUNTIME.search(f) for f in files):
            found.append(sha)
    return found


def collect_source() -> dict[str, Any]:
    """What only the Mac can say about each app's source."""
    apps: dict[str, Any] = {}
    for app in APPS:
        rc, history = _run(
            ["git", "log", f"-{HISTORY_DEPTH}", "--format=%H"], cwd=registry.repo_path(app)
        ) if (registry.repo_path(app) / ".git").exists() else (1, "")
        apps[app.name] = {
            "repo": repo_state(app),
            "history": history.split() if rc == 0 else [],
            "nonruntime": non_runtime_commits(registry.repo_path(app), HISTORY_DEPTH)
            if rc == 0 else [],
            "config_sha": local_config_sha(app),
            "config_sha_head": local_config_head_sha(app),
        }
    return {"collected_at": now(), "apps": apps}


def pull_live() -> str | None:
    """Copy the server's live.json and fast.json here. Returns an error string, or None."""
    env = registry.read_env(JOBS_ENV)
    host, port, home = env.get("NAS_SSH"), env.get("NAS_SSH_PORT", "22"), env.get("NAS_APP_DIR")
    if not (host and home):
        return "nas-jobs/.deploy.env is not configured"
    for name, destination in (("live.json", LIVE_FILE), ("fast.json", FAST_FILE)):
        rc, out = _run(
            ["ssh", "-p", port, "-o", "BatchMode=yes", "-o", f"ConnectTimeout={HTTP_TIMEOUT}", host,
             f"cat '{home}/data/{name}'"],
            timeout=SSH_TIMEOUT,
        )
        if rc != 0:
            return out.strip()[:200] or f"ssh exit {rc}"
        try:
            payload = json.loads(out)
        except ValueError:
            return f"{name} on the server is not valid JSON"
        _write(destination, payload)
    return None


def collect_slow() -> dict[str, Any]:
    tests: dict[str, Any] = {}
    packages: dict[str, Any] = {}
    code: dict[str, Any] = {}
    for app in APPS:
        # A second instance of another App's codebase (news-digest /
        # security-digest) — skip so its repo isn't tested, checked and
        # counted twice under two names.
        if app.codebase_of:
            continue
        tests[app.name] = run_tests(app)
        packages[app.name] = outdated(app)
        # Cheap (a fifth of a second a repo), but it belongs with the other
        # source-side signals: one table, one tier, one timestamp.
        code[app.name] = code_stats(app)
    # homelab is not a deployed app, so it is absent from APPS — but it holds
    # the deploy contract, the backup and vault-sync jobs and this collector,
    # and a total that left it out would not be the total.
    code["homelab (tooling)"] = code_stats(
        App(name="homelab", repo="homelab", container="-")
    )
    return {"collected_at": now(), "tests": tests, "packages": packages, "code": code}


def _read(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(path: Path, payload: dict[str, Any]) -> None:
    """Atomic within a tier: write beside, then rename over."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


#: Keys that only the NAS-side live tier writes at the top level.
_LIVE_TOP = ("backups", "credits", "vault", "vault_health")


def load() -> dict[str, Any]:
    """All tiers, merged for reading. Any may be missing or older.

    `fast` is the live tier laid over the Mac's deploy-check tier, per app: the
    live tier wins for what it measures (health, queues, backups, vault) and the
    Mac tier supplies what only it can (container state, revision, drift).
    `collected_at` is the live tier's, since that is the one that goes stale when
    something stops; the deploy checks keep their own in `deploy_collected_at`.
    Before the first live run exists the Mac tier stands alone, as it used to.
    """
    out: dict[str, Any] = {}
    mac, live, slow = _read(FAST_FILE), _read(LIVE_FILE), _read(SLOW_FILE)
    if mac or live:
        apps: dict[str, Any] = {}
        for name in {*(mac.get("apps") or {}), *(live.get("apps") or {})}:
            apps[name] = {**(mac.get("apps") or {}).get(name, {}), **(live.get("apps") or {}).get(name, {})}
        fast = {**mac, "apps": apps}
        fast["deploy_collected_at"] = mac.get("collected_at")
        if live:
            fast["collected_at"] = live.get("collected_at")
            for key in _LIVE_TOP:
                if key in live:
                    fast[key] = live[key]
        out["fast"] = fast
    if slow:
        out["slow"] = slow
    return out


def _lock(tier: str):
    """Refuse to run a tier twice at once.

    Not just wasteful: family_calendar's suite writes to fixed paths under its
    repo, so two collectors running it together wedge each other until the
    timeout — which then reports as a failing suite. A scheduled run overlapping
    a manual one is the ordinary way that happens.
    """
    import fcntl

    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    handle = (STATUS_DIR / f".{tier}.lock").open("w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--live", action="store_true", help="health, queues, backups, vault (the NAS runs this)")
    ap.add_argument("--pull", action="store_true", help="copy the server's live.json and fast.json here")
    ap.add_argument("--fast", action="store_true", help="containers, revisions, config drift")
    ap.add_argument("--source", action="store_true", help="repo state for the server's collector (Mac)")
    ap.add_argument("--slow", action="store_true", help="test suites and outdated packages")
    args = ap.parse_args()
    if targets := os.environ.get("HOMELAB_TARGETS"):
        registry.load_targets(Path(targets))
    if args.pull:
        error = pull_live()
        print("pulled live.json" if error is None else f"pull failed: {error}")
        return 0 if error is None else 1
    if not (args.live or args.fast or args.source or args.slow):
        args.fast = True

    written = []
    for tier, enabled, gather, target in (
        ("live", args.live, collect_live, LIVE_FILE),
        ("fast", args.fast, collect_fast, FAST_FILE),
        ("source", args.source, collect_source, SOURCE_FILE),
        ("slow", args.slow, collect_slow, SLOW_FILE),
    ):
        if not enabled:
            continue
        held = _lock(tier)
        if held is None:
            print(f"{tier}: another collector is already running — skipped")
            continue
        try:
            _write(target, gather())
            written.append(str(target))
        finally:
            held.close()
    if not written:
        return 0
    print("wrote " + ", ".join(written))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
