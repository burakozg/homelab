#!/usr/bin/env python3
"""Tests for backup-alert, source-backup and the NAS receiver's Pi commands."""
import gzip, hashlib, importlib.machinery, importlib.util, os, shutil, sqlite3, subprocess, tarfile, tempfile, time, unittest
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


class TestBackupExclusions(unittest.TestCase):
    def test_piper_voices_are_left_out_but_their_settings_are_kept(self) -> None:
        backup = importlib.machinery.SourceFileLoader(
            "m920q_backup", str(Path(__file__).with_name("m920q-backup"))).load_module()
        base = "/share/Container/wyoming/piper"
        self.assertTrue(backup.excluded_file(base + "/en_US-amy-low.onnx"))
        self.assertFalse(backup.excluded_file(base + "/en_US-amy-low.onnx.json"))
        self.assertFalse(backup.excluded_file(base + "/voices.json"))
        self.assertFalse(backup.excluded_file("/share/Container/other/model.onnx"))


class TestDatabaseSnapshot(unittest.TestCase):
    """A database an application keeps locked must not hold the whole backup (it did, for nine days)."""

    @staticmethod
    def load():
        return importlib.machinery.SourceFileLoader(
            "m920q_backup", str(Path(__file__).with_name("m920q-backup"))).load_module()

    def make_db(self, tmp):
        path = os.path.join(tmp, "x.db")
        db = sqlite3.connect(path)
        db.execute("create table t (a)"); db.execute("insert into t values (1)"); db.commit(); db.close()
        return path

    def test_a_free_database_is_copied(self):
        backup = self.load()
        with tempfile.TemporaryDirectory() as tmp:
            path = self.make_db(tmp)
            backup.snapshot(path, os.path.join(tmp, "copy"))
            self.assertEqual(sqlite3.connect(os.path.join(tmp, "copy")).execute("select a from t").fetchall(), [(1,)])

    def test_a_locked_database_times_out_instead_of_waiting_for_ever(self):
        backup = self.load()
        with tempfile.TemporaryDirectory() as tmp:
            path = self.make_db(tmp)
            writer = sqlite3.connect(path, isolation_level=None)
            writer.execute("begin exclusive")                  # the application's long write
            started = time.monotonic()
            with self.assertRaises((backup.SnapshotTimeout, sqlite3.OperationalError)):
                backup.snapshot(path, os.path.join(tmp, "copy"), seconds=1, busy=0.2)
            self.assertLess(time.monotonic() - started, 10)
            writer.execute("rollback"); writer.close()

    def test_add_skips_a_locked_database_and_keeps_going(self):
        backup = self.load()
        backup.SKIPPED.clear()
        with tempfile.TemporaryDirectory() as tmp:
            path = self.make_db(tmp)
            other = os.path.join(tmp, "plain.txt"); Path(other).write_text("hello")
            writer = sqlite3.connect(path, isolation_level=None)
            writer.execute("begin exclusive")
            backup.SNAPSHOT_SECONDS = 1
            real = backup.snapshot
            backup.snapshot = lambda p, c, seconds=1, busy=0.2: real(p, c, seconds=1, busy=0.2)
            try:
                with tarfile.open(os.path.join(tmp, "out.tar"), "w") as tar:
                    stage = os.path.join(tmp, "stage"); os.mkdir(stage)
                    backup.add(tar, path, stage)
                    backup.add(tar, other, stage)
                    names = tar.getnames()
            finally:
                backup.snapshot = real
                writer.execute("rollback"); writer.close()
            self.assertEqual(backup.SKIPPED, [path])
            self.assertIn(other.lstrip("/"), names)
            self.assertNotIn(path.lstrip("/"), names)


class TestQuiesce(unittest.TestCase):
    """music-assistant locks its databases exclusively: stop it, copy, start it again."""

    def setUp(self):
        self.backup = TestDatabaseSnapshot.load()
        self.backup.PRECOPY.clear()
        self.calls = []
        self.state = {"running": "true", "fail_copy": False}
        self.real_docker, self.real_snapshot = self.backup.docker, self.backup.snapshot
        self.backup.docker = self.fake_docker

    def tearDown(self):
        self.backup.docker, self.backup.snapshot = self.real_docker, self.real_snapshot

    def fake_docker(self, *args):
        self.calls.append(args[0])
        return self.state["running"] if args[0] == "inspect" else ""

    def folder(self, tmp):
        data = os.path.join(tmp, "data"); os.mkdir(data)
        path = os.path.join(data, "lib.db")
        db = sqlite3.connect(path); db.execute("create table t (a)"); db.commit(); db.close()
        Path(data, "notes.txt").write_text("not a database")
        stage = os.path.join(tmp, "stage"); os.mkdir(stage)
        return data, path, stage

    def test_stops_copies_and_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            data, path, stage = self.folder(tmp)
            self.backup.quiesced_copies(stage, {"app": data})
            self.assertEqual(self.calls, ["inspect", "stop", "start"])
            self.assertEqual(list(self.backup.PRECOPY), [path])
            self.assertTrue(os.path.exists(self.backup.PRECOPY[path]))

    def test_restarts_even_when_the_copy_fails(self):
        def boom(*a, **k): raise RuntimeError("disk full")
        self.backup.snapshot = boom
        with tempfile.TemporaryDirectory() as tmp:
            data, path, stage = self.folder(tmp)
            with self.assertRaises(RuntimeError):
                self.backup.quiesced_copies(stage, {"app": data})
            self.assertEqual(self.calls, ["inspect", "stop", "start"])

    def test_an_app_that_was_stopped_is_not_started(self):
        self.state["running"] = "false"
        with tempfile.TemporaryDirectory() as tmp:
            data, path, stage = self.folder(tmp)
            self.backup.quiesced_copies(stage, {"app": data})
            self.assertEqual(self.calls, ["inspect"])
            self.assertIn(path, self.backup.PRECOPY)

    def test_add_uses_the_copy_taken_while_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            data, path, stage = self.folder(tmp)
            self.backup.quiesced_copies(stage, {"app": data})
            writer = sqlite3.connect(path, isolation_level=None); writer.execute("begin exclusive")
            try:
                with tarfile.open(os.path.join(tmp, "o.tar"), "w") as tar:
                    work = os.path.join(tmp, "w"); os.mkdir(work)
                    self.backup.SKIPPED.clear()
                    self.backup.add(tar, path, work)
                    self.assertIn(path.lstrip("/"), tar.getnames())
                self.assertEqual(self.backup.SKIPPED, [])
            finally:
                writer.execute("rollback"); writer.close()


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


class TestPiBackup(unittest.TestCase):
    def test_checked_only_when_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp, "conf")
            conf.write_text("BACKUP_SSH=a@b\n")
            self.assertNotIn("rhasspy", str(alert.configured(str(conf))))
            conf.write_text("PI_SSH=user@pi.local\n")
            self.assertIn("rhasspy-backup.service", str(alert.configured(str(conf))))

    def test_receiver_stores_checks_and_prunes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp, "m920q")
            base.mkdir()
            shutil.copy(Path(__file__).with_name("receive.sh"), base / "receive.sh")

            def receive(command, data=b""):
                return subprocess.run(["sh", str(base / "receive.sh")], input=data, capture_output=True,
                                      env={**os.environ, "SSH_ORIGINAL_COMMAND": command})

            data = gzip.compress(b"x")
            digest = hashlib.sha256(data).hexdigest()
            self.assertEqual(receive("pi-list").stdout, b"")
            names = [f"rhasspy-202601{d:02}-043000.tar.gz" for d in range(1, 11)]
            for name in names:
                self.assertEqual(receive(f"pi-put {name} {digest}", data).returncode, 0)
            listed = [l.split()[0] for l in receive("pi-list").stdout.decode().splitlines()]
            self.assertEqual(listed, names[-8:])
            self.assertEqual(receive(f"pi-get {names[-1]}").stdout, data)
            # no overwrite, no bad checksum, no path tricks
            self.assertNotEqual(receive(f"pi-put {names[-1]} {digest}", data).returncode, 0)
            self.assertNotEqual(receive(f"pi-put rhasspy-20260201-043000.tar.gz {'0' * 64}", data).returncode, 0)
            self.assertNotEqual(receive("pi-get ../m920q/receive.sh").returncode, 0)
            self.assertEqual(len(list(Path(tmp, "rhasspy").iterdir())), 8)


if __name__ == "__main__":
    unittest.main()
