# nas-dedupe

Finds files in old backup folders on the NAS that also exist, byte for byte, in
the folders you keep, and moves the extra copies to a quarantine folder. Nothing
here deletes a file.

- The scan is a container on the server ([rmlint](https://rmlint.readthedocs.io/)).
  It mounts the NAS shares read-only over SMB and only runs when started.
- `scan.py` applies the policy: a file may go only if it is under `remove_from`
  and an identical copy stays in `keep`.
- `quarantine.sh` runs on the NAS over ssh. It compares each pair again, byte for
  byte, just before renaming the duplicate to
  `<share>/_dedupe-quarantine/<run>/<original path>`.

## Use

1. Create a NAS account with **read-only** access to the shares to scan.
2. `cp deploy.env.example .deploy.env` and `cp dedupe.example.toml dedupe.toml`; fill both in.
3. `./deploy`, then `./deploy credentials` (asks for the NAS account).
4. `./deploy scan`, `./deploy logs`, `./deploy report`.
5. `./deploy quarantine RUN`; `./deploy restore RUN` undoes it.
6. After a few weeks, delete `_dedupe-quarantine` in File Station. Space comes
   back only then, and only once snapshots holding the files expire.

For a second pass comparing the old disks with each other, set
`between_backups = true`; the folder listed first keeps its copy.

## Good to know

- A wrong SMB password can get the server's address blocked by the NAS, which
  would also stop the nightly backups. If a scan fails to mount, fix the
  credentials before trying again.
- The NAS password is stored on the server in `.env` (mode 600) and in docker's
  volume settings, so anyone with docker access there can read it.
- Don't bring Docker back on the NAS for this: its old containers use the same
  addresses as the live ones.
- Dot-files, `@Recycle`, snapshots and the quarantine are always skipped, as are
  names with control characters (listed in `problems.txt`).

Tests: `python3 tests.py` (python >= 3.11).
