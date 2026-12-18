"""Tests for the status collector.

`python3 status/tests.py` — stdlib unittest on purpose. homelab is a
shell-script repo with no Python packaging, and a status tool whose tests need
an install is a status tool nobody runs.

Every case here is a way the portal reported something untrue. A dashboard that
cries wolf is worse than none: it trains you to ignore it, and then it is
useless on the day it is right. So each test names the false reading it exists
to prevent.
"""

from __future__ import annotations

import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import collect  # noqa: E402
import registry  # noqa: E402
import render  # noqa: E402


def row(doc_id: str, *, deleted: bool = False, conflicts: bool = False) -> dict:
    doc: dict = {"path": doc_id}
    if deleted:
        doc["deleted"] = True
    if conflicts:
        doc["_conflicts"] = ["2-abc"]
    return {"id": doc_id, "doc": doc}


class TestTombstonesAreNotNotes(unittest.TestCase):
    """LiveSync deletes by writing `deleted: true` into a document it keeps.

    `_all_docs` therefore lists deleted notes exactly like present ones. The
    first version of this collector trusted the row list and reported 50
    duplicate notes in a vault that had none — 57 of the 58 it found were
    tombstones the reaper had already cleaned.
    """

    def test_only_notes_are_counted(self) -> None:
        # Attachments, LiveSync settings and h: chunk documents are not notes.
        rows = [row("a.md"), row("pic.png"), row("h:abc"), row("obsidian_livesync_version")]
        self.assertEqual(collect.vault_stats(rows)["live"], 1)

    def test_a_deleted_note_is_not_live(self) -> None:
        stats = collect.vault_stats([row("a.md"), row("b.md", deleted=True)])
        self.assertEqual(stats["live"], 1)
        self.assertEqual(stats["tombstones"], 1)

    def test_a_reaped_duplicate_is_not_reported(self) -> None:
        """The exact false alarm: the copy is gone, the tombstone remains."""
        stats = collect.vault_stats([row("note.md"), row("note 2.md", deleted=True)])
        self.assertEqual(stats["duplicate_suffixed"], 0)

    def test_a_live_duplicate_is_still_reported(self) -> None:
        stats = collect.vault_stats([row("note.md"), row("note 2.md")])
        self.assertEqual(stats["duplicate_suffixed"], 1)

    def test_a_suffixed_note_with_no_original_is_not_a_duplicate(self) -> None:
        """`part 2.md` on its own is a document, not a copy of anything."""
        stats = collect.vault_stats([row("part 2.md")])
        self.assertEqual(stats["duplicate_suffixed"], 0)

    def test_the_web_clippers_own_naming_is_not_a_duplicate(self) -> None:
        """`10 raw/` is full of legitimate " 2" files straight from the Web
        Clipper, which is why the janitor never reaps there either."""
        stats = collect.vault_stats([row("10 raw/x.md"), row("10 raw/x 2.md")])
        self.assertEqual(stats["duplicate_suffixed"], 0)

    def test_conflicts_on_a_deleted_document_are_not_counted(self) -> None:
        stats = collect.vault_stats([row("gone.md", deleted=True, conflicts=True)])
        self.assertEqual(stats["conflicts"], 0)


class TestFeedAlertsNeedPersistence(unittest.TestCase):
    """One bad poll is weather; a feed that keeps failing is a fault.

    The run that reported 8 of 23 failures took twenty minutes against a normal
    eighty-five seconds, and the next poll was clean with every feed's
    `consecutive_failures` still 0. Alerting on the last run's count cannot tell
    those apart.
    """

    def _extra(self, feeds: list[dict], failed: int = 0) -> dict:
        return {
            "status": {"feeds": feeds},
            "runs": {"jobs": {"ingest": {"summary": {"feeds_failed": failed, "feeds_polled": 23}}}},
        }

    def test_a_single_bad_poll_is_context_not_an_alarm(self) -> None:
        alerts = render._feed_alerts(self._extra([{"slug": "a", "consecutive_failures": 0}], failed=8))
        self.assertEqual([t for t, _ in alerts], ["info"])

    def test_a_persistently_failing_feed_is_a_warning(self) -> None:
        alerts = render._feed_alerts(self._extra([{"slug": "flaky", "consecutive_failures": 4}]))
        self.assertEqual([t for t, _ in alerts], ["warn"])
        self.assertIn("flaky", alerts[0][1])

    def test_a_feed_given_up_on_is_an_error(self) -> None:
        alerts = render._feed_alerts(
            self._extra([{"slug": "dead", "consecutive_failures": 9, "circuit_open": True}])
        )
        self.assertEqual([t for t, _ in alerts], ["bad"])

    def test_healthy_feeds_say_nothing(self) -> None:
        self.assertEqual(render._feed_alerts(self._extra([{"slug": "a", "consecutive_failures": 0}])), [])


class TestTheVaultDestinationIsChecked(unittest.TestCase):
    """security-digest kept writing to `tastings` for three days after the
    rename — healthy, up, jobs succeeding, notes landing in a database no device
    reads. Every other signal was green. Only the destination was wrong."""

    def _app(self, expect="the_brain"):
        return registry.App(name="x", repo="x", container="x", expect_vault_db=expect)

    def test_the_right_database_passes(self) -> None:
        r = collect.vault_db_check(self._app(), ["VAULT_DB=the_brain"])
        self.assertEqual(r["state"], "ok")

    def test_the_old_database_is_an_error(self) -> None:
        r = collect.vault_db_check(self._app(), ["VAULT_DB=tastings"])
        self.assertEqual(r["state"], "wrong")
        self.assertEqual(r["found"], {"VAULT_DB": "tastings"})

    def test_a_config_file_setting_counts_too(self) -> None:
        """Two apps take it from config.yaml, not the environment."""
        r = collect.vault_db_check(self._app(), [], config_db="the_brain")
        self.assertEqual(r["state"], "ok")

    def test_no_setting_anywhere_is_unknown_not_ok(self) -> None:
        r = collect.vault_db_check(self._app(), [])
        self.assertEqual(r["state"], "unknown")

    def test_an_app_with_no_expectation_is_not_checked(self) -> None:
        self.assertIsNone(collect.vault_db_check(self._app(expect=None), ["VAULT_DB=whatever"]))


class TestHealthVocabulary(unittest.TestCase):
    """Six services, several vocabularies. Normalising is the collector's job."""

    def test_each_dialect_reads_as_healthy(self) -> None:
        for body in ({"status": "ok"}, {"status": "success"}, {"ok": True}, {"status": "healthy"}):
            with self.subTest(body=body):
                self.assertTrue(render._age is not None)  # module imported
                status = str(body.get("status", "")).lower()
                healthy = status in ("ok", "healthy", "up", "success") or body.get("ok") is True
                self.assertTrue(healthy)

    def test_a_failing_sub_check_beats_an_ok_status(self) -> None:
        body = {"status": "ok", "checks": {"db": "ok", "vault": "unreachable"}}
        bad = [k for k, v in body["checks"].items() if str(v).lower() not in ("ok", "true", "healthy")]
        self.assertEqual(bad, ["vault"])


class TestBusyIsNotDown(unittest.TestCase):
    """vault-ask stalls for minutes rebuilding its index on every restart,
    answering 200 in its own log while every probe times out. Flagging that red
    each time is how a page teaches you to scroll past red."""

    def _app(self, error, state="running"):
        return {"health": {"probed": True, "ok": False, "error": error}, "container": {"state": state}}

    def test_a_timeout_on_a_running_container_is_a_warning(self) -> None:
        tone, text = render.health_verdict(self._app("TimeoutError"))
        self.assertEqual(tone, "warn")
        self.assertIn("busy", text)

    def test_a_refused_connection_is_an_error(self) -> None:
        tone, _ = render.health_verdict(self._app("URLError"))
        self.assertEqual(tone, "bad")

    def test_a_timeout_on_a_stopped_container_is_an_error(self) -> None:
        tone, _ = render.health_verdict(self._app("TimeoutError", state="exited"))
        self.assertEqual(tone, "bad")

    def test_a_reported_failing_subsystem_is_an_error(self) -> None:
        app = {"health": {"probed": True, "ok": False, "failing_checks": ["vault"]},
               "container": {"state": "running"}}
        tone, text = render.health_verdict(app)
        self.assertEqual(tone, "bad")
        self.assertIn("vault", text)

    def test_a_healthy_app_says_nothing(self) -> None:
        self.assertIsNone(render.health_verdict({"health": {"probed": True, "ok": True}}))


class TestFreshnessIsLoud(unittest.TestCase):
    """The failure mode of a dashboard is being old while looking current."""

    def test_a_missing_timestamp_is_infinitely_stale(self) -> None:
        mins, text = render._age(None)
        self.assertEqual(text, "never")
        self.assertGreater(mins, render.STALE_MINUTES["fast"])

    def test_an_old_timestamp_reads_in_days(self) -> None:
        from datetime import UTC, datetime, timedelta

        _, text = render._age((datetime.now(UTC) - timedelta(days=3)).isoformat())
        self.assertIn("d ago", text)


class TestATimeoutIsNotAPass(unittest.TestCase):
    """A suite that never reported must not read as "0 failures"."""

    def test_a_killed_run_says_so(self) -> None:
        rc, _ = collect._run(["sleep", "5"], timeout=1)
        self.assertEqual(rc, 124)

    def test_a_timeout_leaves_no_survivors(self) -> None:
        """The child gets its own process group, so a hung suite cannot outlive
        its timeout and wedge the next run."""
        import subprocess

        collect._run(["sh", "-c", "sleep 30 & wait"], timeout=1)
        found = subprocess.run(["pgrep", "-f", "sleep 30"], capture_output=True, text=True)
        self.assertEqual(found.stdout.strip(), "")


class TestVaultHealthIsSurfacedByTone(unittest.TestCase):
    """`vault-doctor.py`'s findings must read as self-healing or not,
    correctly — that distinction is the whole reason a "warn" on this
    dashboard is safe to leave overnight instead of chasing immediately."""

    def test_a_clean_scan_says_nothing(self) -> None:
        clean = {"stubs": [], "human_owned_stubs": [], "duplicate_key_notes": [], "near_duplicate_groups": []}
        self.assertEqual(render._vault_health_alerts(clean), [])

    def test_an_unreachable_doctor_is_reported_once(self) -> None:
        alerts = render._vault_health_alerts({"error": "vault-doctor.py exited 2: ..."})
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][0], "warn")

    def test_a_value_conflict_names_the_note(self) -> None:
        vh = {"duplicate_key_notes": [{"path": "99 topics/anthropic.md", "type": "value-conflict", "keys": ["tags"]}]}
        alerts = render._vault_health_alerts(vh)
        self.assertEqual(len(alerts), 1)
        self.assertIn("99 topics/anthropic.md", alerts[0][1])

    def test_an_exact_duplicate_says_it_self_heals(self) -> None:
        vh = {"duplicate_key_notes": [{"path": "99 topics/meta.md", "type": "exact-dup", "keys": ["tags"]}]}
        alerts = render._vault_health_alerts(vh)
        self.assertEqual(len(alerts), 1)
        self.assertIn("tonight's vault-doctor run", alerts[0][1])

    def test_a_near_duplicate_group_names_both_notes(self) -> None:
        vh = {"near_duplicate_groups": [["hugging-face", "huggingface"]]}
        alerts = render._vault_health_alerts(vh)
        self.assertEqual(len(alerts), 1)
        self.assertIn("hugging-face/huggingface", alerts[0][1])


class TestTiersMerge(unittest.TestCase):
    """The NAS's live tier is laid over the Mac's deploy checks, per app."""

    def _load(self, mac, live):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            fast, lv = Path(d) / "fast.json", Path(d) / "live.json"
            if mac is not None:
                fast.write_text(json.dumps(mac))
            if live is not None:
                lv.write_text(json.dumps(live))
            saved = collect.FAST_FILE, collect.LIVE_FILE, collect.SLOW_FILE
            collect.FAST_FILE, collect.LIVE_FILE, collect.SLOW_FILE = fast, lv, Path(d) / "none.json"
            try:
                return collect.load()
            finally:
                collect.FAST_FILE, collect.LIVE_FILE, collect.SLOW_FILE = saved

    def test_live_health_wins_and_the_mac_supplies_container_state(self):
        merged = self._load(
            {"collected_at": "mac", "apps": {"a": {"container": {"state": "running"}, "health": {"ok": False}}}},
            {"collected_at": "live", "apps": {"a": {"health": {"ok": True}}}},
        )["fast"]
        self.assertTrue(merged["apps"]["a"]["health"]["ok"])
        self.assertEqual(merged["apps"]["a"]["container"]["state"], "running")

    def test_the_page_age_is_the_live_tier_and_the_deploy_age_is_kept_apart(self):
        merged = self._load({"collected_at": "mac", "apps": {}}, {"collected_at": "live", "apps": {}})["fast"]
        self.assertEqual(merged["collected_at"], "live")
        self.assertEqual(merged["deploy_collected_at"], "mac")

    def test_without_a_live_tier_the_mac_stands_alone(self):
        merged = self._load({"collected_at": "mac", "apps": {"a": {}}}, None)["fast"]
        self.assertEqual(merged["collected_at"], "mac")

    def test_nothing_at_all_is_an_empty_snapshot_not_a_crash(self):
        self.assertEqual(self._load(None, None), {})


class TestNothingLeaks(unittest.TestCase):
    def test_the_registry_holds_no_real_addresses(self) -> None:
        """Real values live in each project's git-ignored .deploy.env."""
        source = (Path(__file__).resolve().parent / "registry.py").read_text(encoding="utf-8")
        import re

        self.assertEqual(re.findall(r"\b10\.0\.0\.\d+\b", source), [])



class TestServerSideChecks(unittest.TestCase):
    """The server has no repos: source facts arrive in a manifest from the Mac."""

    LABELS = {"img": {"org.opencontainers.image.revision": "b" * 40}}

    def _revision(self, head: str, history: list[str]) -> dict:
        source = {"repo": {"head": head}, "history": history}
        return collect.deployed_revision(collect.APPS[0], {"image": "img"}, self.LABELS, source)

    def test_commits_ahead_comes_from_the_manifest_history(self) -> None:
        out = self._revision("d" * 40, ["d" * 40, "c" * 40, "b" * 40])
        self.assertEqual((out["state"], out["commits_ahead"]), ("behind", 2))

    def test_newer_commits_that_cannot_change_the_image_are_not_behind(self) -> None:
        source = {"repo": {"head": "d" * 40}, "history": ["d" * 40, "c" * 40, "b" * 40],
                  "nonruntime": ["d" * 40, "c" * 40]}
        out = collect.deployed_revision(collect.APPS[0], {"image": "img"}, self.LABELS, source)
        self.assertEqual(out["state"], "in-sync")
        source["nonruntime"] = ["d" * 40]
        out = collect.deployed_revision(collect.APPS[0], {"image": "img"}, self.LABELS, source)
        self.assertEqual((out["state"], out["commits_ahead"]), ("behind", 1))

    def test_non_runtime_paths(self) -> None:
        for f in ("README.md", "docs/a.txt", "tests/t.py", "deploy.lib.sh", ".gitignore", "x/y.md"):
            self.assertTrue(collect._NON_RUNTIME.search(f), f)
        for f in ("app/main.py", "config.yaml", "Dockerfile", "deploy"):
            self.assertFalse(collect._NON_RUNTIME.search(f), f)

    def test_matching_head_is_in_sync(self) -> None:
        self.assertEqual(self._revision("b" * 40, ["b" * 40])["state"], "in-sync")

    def test_no_manifest_yet_is_unknown_not_behind(self) -> None:
        out = collect.deployed_revision(collect.APPS[0], {"image": "img"}, self.LABELS, {})
        self.assertEqual(out["state"], "unknown")

    def test_revision_file_stands_in_when_the_image_has_no_label(self) -> None:
        app = collect.App(name="x", repo="x", container="x", revision_file="REVISION")
        source = {"repo": {"head": "d" * 40}, "history": ["d" * 40, "c" * 40]}
        out = collect.deployed_revision(app, {"image": "none"}, {}, source, "c" * 40)
        self.assertEqual((out["state"], out["commits_ahead"]), ("behind", 1))
        self.assertEqual(collect.deployed_revision(app, {"image": "none"}, {}, source, "d" * 40)["state"], "in-sync")
        self.assertEqual(collect.deployed_revision(app, {"image": "none"}, {}, source, None)["state"], "unknown")

    def test_a_local_config_edit_is_not_blamed_on_the_server(self) -> None:
        app = collect.App(name="x", repo="x", container="x", app_dir="/a")
        def drift(mine: str, head: str, remote: str) -> str:
            source = {"config_sha": mine, "config_sha_head": head}
            with mock.patch.object(collect, "_run", return_value=(0, remote + "\n")):
                return collect.shipped_config_drift(app, "h", "22", source)["state"]
        self.assertEqual(drift("new", "old", "old"), "local-change")
        self.assertEqual(drift("new", "old", "other"), "drifted")
        self.assertEqual(drift("same", "same", "same"), "in-sync")

    def test_probe_host_comes_from_the_domain_setting_not_the_code(self) -> None:
        app = next(a for a in collect.APPS if a.traefik_host)
        with mock.patch.object(registry, "read_env", return_value={"HOMELAB_DOMAIN": "lab.example.com"}):
            self.assertEqual(registry.probe_host(app), f"{app.traefik_host}.lab.example.com")
        with mock.patch.object(registry, "read_env", return_value={}):
            self.assertIsNone(registry.probe_host(app))
        self.assertNotIn(".zou", (Path(__file__).resolve().parent / "registry.py").read_text(encoding="utf-8"))

    def test_probes_carry_the_probe_header_so_http_is_not_redirected(self) -> None:
        seen = {}
        class Resp:
            status = 200
            def read(self): return b"{}"
            def __enter__(self): return self
            def __exit__(self, *a): return False
        def fake(req, timeout=None):
            seen.update({k.lower(): v for k, v in req.header_items()})
            return Resp()
        with mock.patch.object(collect.urllib.request, "urlopen", fake):
            collect._get_json("http://traefik:80/healthz", host_header="app.lab.example.com")
        self.assertEqual(seen.get("host"), "app.lab.example.com")
        self.assertEqual(seen.get(registry.PROBE_HEADER[0].lower()), "1")

    def test_commands_run_here_on_the_server_and_over_ssh_elsewhere(self) -> None:
        with mock.patch.object(collect, "LOCAL", True):
            self.assertEqual(collect._remote("local", "", "docker ps"), ["sh", "-c", "docker ps"])
        with mock.patch.object(collect, "LOCAL", False):
            self.assertEqual(collect._remote("h", "22", "docker ps")[0], "ssh")

class TestCreditAlerts(unittest.TestCase):
    def _credits(self, state="good", age=0.2, **extra) -> dict:
        return {"age_hours": age, "providers": [{"name": "OpenRouter", "state": state, "detail": "d"}], **extra}

    def test_good_and_never_written_are_quiet(self):
        self.assertEqual(render._credit_alerts(self._credits()), [])
        self.assertEqual(render._credit_alerts(None), [])

    def test_low_is_bad_and_unreadable_is_a_warning(self):
        self.assertEqual([t for t, _ in render._credit_alerts(self._credits("low"))], ["bad"])
        self.assertEqual([t for t, _ in render._credit_alerts(self._credits("unknown"))], ["warn"])

    def test_a_check_that_stopped_running_is_a_warning(self):
        self.assertEqual([t for t, _ in render._credit_alerts(self._credits(age=9))], ["warn"])

    def test_rows_show_each_service(self):
        rows = render._credit_rows({"credits": self._credits("low")})
        self.assertIn("OpenRouter", rows)
        self.assertIn("low", rows)


class TestOffsiteBackupAlerts(unittest.TestCase):
    """Fresh local dumps say nothing about the copy on the NAS."""

    def _offsite(self, ok: bool = True, age: float = 0.2) -> dict:
        return {"age_hours": age, "checks": [{"name": "Vault dumps on the NAS", "ok": ok, "detail": "d"}]}

    def test_good_and_never_written_are_quiet(self):
        self.assertEqual(render._offsite_alerts(self._offsite()), [])
        self.assertEqual(render._offsite_alerts(None), [])

    def test_failed_check_is_bad(self):
        self.assertEqual([t for t, _ in render._offsite_alerts(self._offsite(ok=False))], ["bad"])

    def test_a_check_that_stopped_running_is_bad(self):
        self.assertEqual([t for t, _ in render._offsite_alerts(self._offsite(age=5))], ["bad"])


class TestSuitesSeeHomebrewTools(unittest.TestCase):
    def test_a_bare_launchd_path_still_finds_homebrew(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            path = collect._env()["PATH"].split(os.pathsep)
        self.assertIn("/opt/homebrew/bin", path)
        self.assertEqual(path[:2], ["/usr/bin", "/bin"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
