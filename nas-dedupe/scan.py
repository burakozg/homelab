#!/usr/bin/env python3
"""Plan which duplicate files can go. Never changes a file it scans.

  scan.py scan CONFIG DATA_ROOT OUT   write OUT/<run>/{plan.tsv,summary.txt,...}

rmlint does the content comparison. This picks the files worth comparing and
applies the policy: a file may only go if it is under `remove_from` AND an
identical file stays, in `keep` (or, with between_backups, in an earlier
`remove_from` folder).
"""
import fnmatch
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from collections import defaultdict

QUARANTINE = "_dedupe-quarantine"
# Always skipped, whatever the config says: NAS internals and our own quarantine.
ALWAYS_EXCLUDE = [".*", "@Recycle", "@Recently-Snapshot", "@eaDir", QUARANTINE]


# "a copy.mov", "a (1).mov", "td backup 2. kopya": only used to pick which of
# several identical files stays, never to decide that files are identical.
COPY_NAME = re.compile(r"\b(copy|kopya|kopyası)\b|\(\d+\)$", re.IGNORECASE)


class ConfigError(Exception):
    pass


def clean_path(p):
    parts = p.strip("/").split("/")
    if not p.strip("/") or any(x in ("", ".", "..") for x in parts):
        raise ConfigError(f"bad path in config: {p!r}")
    return "/".join(parts)


def inside(path, root):
    return path == root or path.startswith(root + "/")


def load_config(path):
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    known = {"keep", "remove_from", "exclude", "min_size_mb", "match_name", "between_backups", "separate"}
    if set(raw) - known:
        raise ConfigError(f"unknown settings: {sorted(set(raw) - known)}")
    cfg = {
        "keep": [clean_path(p) for p in raw.get("keep", [])],
        "remove_from": [clean_path(p) for p in raw.get("remove_from", [])],
        "exclude": list(raw.get("exclude", [])),
        "min_size": int(float(raw.get("min_size_mb", 1)) * 1024 * 1024),
        "match_name": bool(raw.get("match_name", True)),
        "between_backups": bool(raw.get("between_backups", False)),
        "separate": [[clean_path(p) for p in ps] for ps in raw.get("separate", [])],
    }
    if not cfg["remove_from"]:
        raise ConfigError("remove_from is empty: list the old backup folders first")
    if not cfg["keep"] and not cfg["between_backups"]:
        raise ConfigError("keep is empty: list the folders that must never lose a file")
    roots = cfg["keep"] + cfg["remove_from"]
    for i, a in enumerate(roots):
        for b in roots[i + 1:]:
            if inside(a, b) or inside(b, a):
                raise ConfigError(f"folders overlap: {a!r} and {b!r}")
    for p in (p for ps in cfg["separate"] for p in ps):
        # A typo here would silently mix what must stay apart.
        if not any(inside(p, r) or inside(r, p) for r in roots):
            raise ConfigError(f"separate names a folder that is not scanned: {p!r}")
    cfg["min_size"] = max(cfg["min_size"], 1)
    return cfg


def excluded(rel, name, patterns):
    """Patterns with a slash match the path from the share; others match a name."""
    for p in ALWAYS_EXCLUDE + patterns:
        if fnmatch.fnmatchcase(rel if "/" in p else name, p.strip("/") if "/" in p else p):
            return True
    return False


def walk(data, root, cfg, problems):
    top = os.path.join(data, root)
    if not os.path.isdir(top):
        raise ConfigError(f"folder not found: {root}")
    # A share that mounted but cannot be listed must not look like an empty one.
    os.listdir(top)
    for d, dirs, files in os.walk(top, onerror=lambda e: problems.append(str(e))):
        rel_d = os.path.relpath(d, data)
        dirs[:] = [x for x in sorted(dirs)
                   if not excluded(f"{rel_d}/{x}", x, cfg["exclude"])
                   and not os.path.islink(os.path.join(d, x))]
        for name in files:
            rel = f"{rel_d}/{name}"
            if excluded(rel, name, cfg["exclude"]):
                continue
            full = os.path.join(d, name)
            try:
                if os.path.islink(full) or not os.path.isfile(full):
                    continue
                size = os.path.getsize(full)
            except OSError as e:
                problems.append(str(e))
                continue
            if size < cfg["min_size"]:
                continue
            # The plan is tab-separated and its paths reach a shell on the NAS.
            try:
                rel.encode("utf-8")
            except UnicodeEncodeError:
                problems.append(f"skipped, name is not UTF-8: {rel!r}")
                continue
            if any(ord(c) < 32 or ord(c) == 127 for c in rel):
                problems.append(f"skipped, control character in name: {rel!r}")
                continue
            yield rel, size


def rank(rel, cfg):
    """(0, n) for a keep folder, (1, n) for a remove_from folder; lower is kept."""
    for tier, roots in enumerate((cfg["keep"], cfg["remove_from"])):
        for n, root in enumerate(roots):
            if inside(rel, root):
                return tier, n
    raise ValueError(f"path outside every configured folder: {rel}")


def pool(rel, cfg):
    """Files in different pools are never duplicates of each other."""
    for n, roots in enumerate(cfg["separate"], 1):
        if any(inside(rel, r) for r in roots):
            return n
    return 0


def preference(rel, cfg):
    """Sort key; the lowest stays. Folder order, then names that don't look like copies."""
    d, name = os.path.split(rel)
    parts = d.split("/") + [os.path.splitext(name)[0]]
    return rank(rel, cfg), sum(bool(COPY_NAME.search(p)) for p in parts), d, len(name), name


def choose(group, cfg):
    """[(remove, keep)] for one set of identical files."""
    ordered = sorted(group, key=lambda r: preference(r, cfg))
    keeper = ordered[0]
    if rank(keeper, cfg)[0] == 1 and not cfg["between_backups"]:
        return []
    return [(r, keeper) for r in ordered[1:] if rank(r, cfg)[0] == 1]


def worth_comparing(files, cfg):
    groups = defaultdict(list)
    for rel, size in files:
        groups[(pool(rel, cfg), size, os.path.basename(rel) if cfg["match_name"] else "")].append(rel)
    return [r for g in groups.values() if len(g) > 1 and choose(g, cfg) for r in g]


def run_rmlint(data, rels, cfg, out_json):
    cmd = ["rmlint", "-T", "df", "--size", "1", "--hidden", "--limit-mem", "512M",
           "-o", f"json:{out_json}", "-0"]
    if cfg["match_name"]:
        cmd.append("-b")
    stdin = b"".join(os.fsencode(os.path.join(data, r)) + b"\0" for r in rels)
    subprocess.run(cmd, input=stdin, check=True, cwd=os.path.dirname(out_json))


def identical_groups(data, out_json, sizes, cfg):
    with open(out_json, encoding="utf-8", errors="surrogateescape") as f:
        entries = json.load(f)
    groups = defaultdict(set)
    for e in entries:
        if e.get("type") != "duplicate_file":
            continue
        rel = os.path.relpath(e["path"], data)
        # Only files we handed over, unchanged in size since.
        if sizes.get(rel) != e["size"] or not e.get("checksum"):
            continue
        name = os.path.basename(rel) if cfg["match_name"] else ""
        groups[(pool(rel, cfg), e["checksum"], e["size"], name)].add(rel)
    return [g for g in groups.values() if len(g) > 1]


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def scan(config, data, out):
    cfg = load_config(config)
    run = time.strftime("%Y%m%d-%H%M%S")
    outdir = os.path.join(out, run)
    os.makedirs(outdir)
    problems, sizes = [], {}
    for root in cfg["keep"] + cfg["remove_from"]:
        before = len(sizes)
        for rel, size in walk(data, root, cfg, problems):
            sizes[rel] = size
        print(f"listed {root}: {len(sizes) - before} files", flush=True)
    todo = worth_comparing(sizes.items(), cfg)
    print(f"comparing contents of {len(todo)} files, "
          f"{human(sum(sizes[r] for r in todo))} at most", flush=True)
    pairs = []
    if todo:
        out_json = os.path.join(outdir, "rmlint.json")
        run_rmlint(data, todo, cfg, out_json)
        for g in identical_groups(data, out_json, sizes, cfg):
            pairs += choose(g, cfg)
    pairs.sort()
    with open(os.path.join(outdir, "plan.tsv"), "w", encoding="utf-8") as f:
        for r, k in pairs:
            f.write(f"{r}\t{k}\t{sizes[r]}\n")
    with open(os.path.join(outdir, "problems.txt"), "w", errors="backslashreplace") as f:
        f.writelines(p + "\n" for p in problems)
    per = defaultdict(lambda: [0, 0])
    for r, _ in pairs:
        root = next(x for x in cfg["remove_from"] if inside(r, x))
        # One level below the backup folder: enough to spot a surprise.
        rest = r[len(root) + 1:].split("/")
        key = f"{root}/{rest[0]}" if len(rest) > 1 else root
        per[key][0] += 1
        per[key][1] += sizes[r]
    lines = [f"run {run}", f"files listed:       {len(sizes)}",
             f"duplicates to move: {len(pairs)}, {human(sum(sizes[r] for r, _ in pairs))}",
             f"skipped/unreadable: {len(problems)} (problems.txt)", ""]
    lines += [f"{human(b):>10}  {n:>7} files  {k}"
              for k, (n, b) in sorted(per.items(), key=lambda x: -x[1][1])]
    text = "\n".join(lines) + "\n"
    with open(os.path.join(outdir, "summary.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    print(text, flush=True)


def main(argv):
    try:
        if len(argv) == 4 and argv[0] == "scan":
            scan(*argv[1:])
        else:
            print(__doc__)
            return 2
    except (ConfigError, OSError, tomllib.TOMLDecodeError, subprocess.CalledProcessError) as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
