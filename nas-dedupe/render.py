#!/usr/bin/env python3
"""Write the compose file: one read-only SMB volume per share in the config.

  render.py CONFIG USER(uid:gid) OUT

JSON is valid YAML, so names with spaces or accents need no quoting rules here.
Credentials stay ${...}: compose fills them from .env on the server.
"""
import json
import sys

import scan


def build(shares, user):
    uid, gid = user.split(":")
    opts = ("addr=${SMB_HOST:?},username=${SMB_USER:?run ./deploy credentials},"
            "password=${SMB_PASSWORD:?run ./deploy credentials},"
            f"ro,vers=3.0,iocharset=utf8,uid={uid},gid={gid},nosuid,nodev,noexec")
    return {
        "name": "nas-dedupe",
        "services": {"scan": {
            "image": "nas-dedupe:1",
            "user": user,
            "read_only": True,
            "tmpfs": ["/tmp"],
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "network_mode": "none",
            "mem_limit": "2g",
            "cpus": 2,
            "volumes": [f"share{i}:/data/{s}:ro" for i, s in enumerate(shares)]
            + ["/etc/localtime:/etc/localtime:ro", "./dedupe.toml:/config/dedupe.toml:ro", "./out:/out"],
        }},
        "volumes": {f"share{i}": {"driver_opts": {
            "type": "cifs", "device": "//${SMB_HOST:?}/" + s, "o": opts}}
            for i, s in enumerate(shares)},
    }


if __name__ == "__main__":
    config, user, out = sys.argv[1:]
    try:
        cfg = scan.load_config(config)
    except (scan.ConfigError, OSError, ValueError) as e:
        sys.exit(f"✗ {config}: {e}")
    names = list(dict.fromkeys(p.split("/")[0] for p in cfg["keep"] + cfg["remove_from"]))
    if any(c in n for n in names for c in ":$"):
        sys.exit("✗ share names with ':' or '$' are not supported")
    with open(out, "w") as f:
        json.dump(build(names, user), f, indent=2, ensure_ascii=False)
    print(f"✓ Wrote {out} ({', '.join(names)})")
