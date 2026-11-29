#!/usr/bin/env python3
"""Tests for backup-alert's mailing decision and for source-backup."""
import importlib.machinery, importlib.util, subprocess, tarfile, tempfile, unittest
from pathlib import Path

_loader = importlib.machinery.SourceFileLoader("backup_alert", str(Path(__file__).with_name("backup-alert")))
alert = importlib.util.module_from_spec(importlib.util.spec_from_loader("backup_alert", _loader))
_loader.exec_module(alert)

_loader = importlib.machinery.SourceFileLoader("source_backup", str(Path(__file__).with_name("source-backup")))
source = importlib.util.module_from_spec(importlib.util.spec_from_loader("source_backup", _loader))
_loader.exec_module(source)

DAY = 24 * 3600


class TestDecide(unittest.TestCase):
    def test_one_bad_run_is_not_an_alert(self):
        mail, state = alert.decide({}, False, 1000)
        self.assertIsNone(mail)
        self.assertEqual(state["bad_runs"], 1)

    def test_second_bad_run_mails_once_then_daily(self):
        _, state = alert.decide({}, False, 1000)
        mail, state = alert.decide(state, False, 2800)
        self.assertEqual(mail, "problem")
        mail, state = alert.decide(state, False, 4600)
        self.assertIsNone(mail)
        mail, _ = alert.decide(state, False, 2800 + DAY)
        self.assertEqual(mail, "problem")

    def test_recovery_is_mailed_only_after_an_alert(self):
        self.assertEqual(alert.decide({"bad_runs": 3, "last_mail": 5}, True, 9), ("recovered", {}))
        self.assertEqual(alert.decide({"bad_runs": 1, "last_mail": None}, True, 9), (None, {}))

    def test_subject_names_what_failed(self):
        results = [{"name": "A", "ok": True, "detail": ""}, {"name": "B", "ok": False, "detail": "old"}]
        subject, body = alert.compose("problem", results)
        self.assertTrue(subject.endswith(": B"))
        self.assertIn("FAILED  B: old", body)


class TestSourceBackup(unittest.TestCase):
    def test_secrets_are_left_out_but_examples_kept(self):
        for name in (".env", ".deploy.env", "a/.env.bak", "x.pem", "id_ed25519"):
            self.assertTrue(source.is_secret(name), name)
        for name in (".env.example", "deploy.env.example", "main.py", "environment.md"):
            self.assertFalse(source.is_secret(name), name)

    def test_copy_holds_branches_and_uncommitted_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, stage = Path(tmp, "projects", "app"), Path(tmp, "stage")
            repo.mkdir(parents=True)
            stage.mkdir()
            def git(*a):
                subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                               check=True, capture_output=True)
            git("init", "-q")
            (repo / ".gitignore").write_text("ignored.txt\n")
            git("add", ".")
            git("commit", "-qm", "one")
            git("branch", "side")
            for name in ("new.txt", "ignored.txt", ".env", "folder with space.txt"):
                (repo / name).write_text("x")
            count, notes = source.build(repo.parent, stage, [], [])
            self.assertEqual(count, 1)
            self.assertIn("app: left out .env", notes)
            with tarfile.open(stage / "local-files" / "app-uncommitted.tar.gz") as tar:
                self.assertEqual(sorted(tar.getnames()), ["folder with space.txt", "new.txt"])
            heads = subprocess.run(["git", "bundle", "list-heads", str(stage / "repos" / "app.bundle")],
                                   check=True, capture_output=True, text=True).stdout
            self.assertIn("refs/heads/side", heads)

    def test_only_a_folder_called_source_is_replaced(self):
        with self.assertRaises(SystemExit):
            source.upload("/nonexistent", {"target": "/share/backups"})


if __name__ == "__main__":
    unittest.main()
