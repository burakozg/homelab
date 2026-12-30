"""Policy and quarantine tests. Run: python3 tests.py (needs python >= 3.11)"""
import json
import os
import subprocess
import tempfile
import unittest

import scan

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = {"keep": ["ph/A", "ph/B"], "remove_from": ["old/Backup-1", "old/Backup-2"],
       "exclude": ["*.lrdata", "old/Backup-1/VMs"], "min_size": 1,
       "match_name": True, "between_backups": False, "separate": []}


def write(root, rel, data):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(data)


class Policy(unittest.TestCase):
    def config(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
            f.write(text)
            f.flush()
            return scan.load_config(f.name)

    def test_keep_never_removed(self):
        g = ["ph/B/x", "ph/A/x", "old/Backup-2/x", "old/Backup-1/x"]
        self.assertEqual(scan.choose(g, CFG),
                         [("old/Backup-1/x", "ph/A/x"), ("old/Backup-2/x", "ph/A/x")])

    def test_no_keeper_means_nothing_goes(self):
        self.assertEqual(scan.choose(["old/Backup-1/x", "old/Backup-2/x"], CFG), [])

    def test_between_backups_keeps_the_first(self):
        g = ["old/Backup-2/x", "old/Backup-1/x"]
        self.assertEqual(scan.choose(g, dict(CFG, between_backups=True)),
                         [("old/Backup-2/x", "old/Backup-1/x")])

    def test_original_name_is_kept(self):
        cfg = dict(CFG, between_backups=True, match_name=False)
        b = "old/Backup-1/"
        for keep, *others in (["a.mov", "a (1).mov", "a copy.mov", "a 2.mov"],
                              ["z/a.mov", "b 2. kopya/a.mov"]):
            got = scan.choose([b + o for o in others] + [b + keep], cfg)
            self.assertEqual({k for _, k in got}, {b + keep})
            self.assertEqual({r for r, _ in got}, {b + o for o in others})

    def test_separate_pools_never_match(self):
        cfg = dict(CFG, between_backups=True, separate=[["old/Backup-2"]])
        a, b, c = "old/Backup-1/x", "old/Backup-2/x", "old/Backup-2/y/x"
        self.assertEqual(scan.worth_comparing([(a, 5), (b, 5)], cfg), [])
        self.assertEqual(scan.worth_comparing([(a, 5), (b, 5), (c, 5)], cfg), [b, c])
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            json.dump([{"type": "duplicate_file", "path": "/data/" + p, "size": 5,
                        "checksum": "h"} for p in (a, b, c)], f)
            f.flush()
            self.assertEqual(scan.identical_groups("/data", f.name, {a: 5, b: 5, c: 5}, cfg), [{b, c}])

    def test_bad_configs(self):
        for t in ('keep=["a"]', 'remove_from=["a"]', 'keep=["a"]\nremove_from=["a/b"]',
                  'keep=["a"]\nremove_from=["b/../c"]', 'keep=["a"]\nremove_from=["b"]\nx=1',
                  'keep=["a"]\nremove_from=["b"]\nseparate=[["c"]]'):
            with self.assertRaises(scan.ConfigError, msg=t):
                self.config(t)

    def test_similar_prefix_is_not_overlap(self):
        self.config('keep=["s/Backup-10"]\nremove_from=["s/Backup-1"]')

    def test_excludes(self):
        for rel in ("x/@Recycle", "x/a.lrdata", "old/Backup-1/VMs", "x/_dedupe-quarantine", "x/.DS_Store"):
            self.assertTrue(scan.excluded(rel, rel.split("/")[-1], CFG["exclude"]), rel)
        self.assertFalse(scan.excluded("old/Backup-2/VMs", "VMs", CFG["exclude"]))


class Quarantine(unittest.TestCase):
    RUN = "20260101-000000"

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        self.root = os.path.join(self.d, "share")

    def run_it(self, mode, plan=()):
        p, log = os.path.join(self.d, "plan"), os.path.join(self.d, "log")
        if plan:
            with open(p, "w") as f:
                f.writelines(f"{a}\t{b}\t1\n" for a, b in plan)
        sh = os.path.join(HERE, "quarantine.sh")
        env = dict(os.environ)
        if os.uname().sysname == "Darwin":  # BSD stat has no -c
            b = os.path.join(self.d, "bin")
            os.makedirs(b, exist_ok=True)
            with open(os.path.join(b, "stat"), "w") as f:
                f.write('#!/bin/sh\nshift 2\nexec /usr/bin/stat -f %d "$@"\n')
            os.chmod(os.path.join(b, "stat"), 0o755)
            env["PATH"] = b + ":" + env["PATH"]
        return subprocess.run(["/bin/bash", sh, mode, self.RUN, p, log, self.root],
                              capture_output=True, text=True, env=env).stdout

    def has(self, rel):
        return os.path.exists(os.path.join(self.root, rel))

    def test_move_and_restore(self):
        name = "Düğün $(x) 'q' \"d\"  .jpg "
        write(self.root, "ph/A/" + name, "same")
        write(self.root, "old/B/" + name, "same")
        self.assertIn("moved: 1, skipped: 0", self.run_it("move", [("old/B/" + name, "ph/A/" + name)]))
        self.assertFalse(self.has("old/B/" + name))
        self.assertTrue(self.has("ph/A/" + name))
        self.assertTrue(self.has(f"old/_dedupe-quarantine/{self.RUN}/B/{name}"))
        self.assertIn("restored: 1, skipped: 0", self.run_it("restore"))
        self.assertTrue(self.has("old/B/" + name))

    def test_refusals(self):
        write(self.root, "ph/A/x", "one")
        write(self.root, "old/B/x", "two")
        write(self.root, "old/B/y", "one")
        os.link(os.path.join(self.root, "ph/A/x"), os.path.join(self.root, "old/B/link"))
        out = self.run_it("move", [("old/B/x", "ph/A/x"), ("old/B/y", "ph/A/gone"),
                                   ("old/B/link", "ph/A/x"), ("old/../old/B/y", "ph/A/x")])
        self.assertIn("moved: 0, skipped: 4", out)
        for why in ("contents differ", "keep is missing", "same file", "unsafe path"):
            self.assertIn(why, out)


if __name__ == "__main__":
    unittest.main()
