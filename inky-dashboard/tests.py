"""python3 -m unittest tests -v  (stdlib only)"""
import json, tempfile, unittest
from datetime import datetime
from pathlib import Path

import build, live, security

NOW = datetime(2026, 12, 30, 5, 0)


def snap(**over):
    s = {"fast": {"apps": {
            "a": {"container": {"state": "running"}, "health": {"probed": True, "ok": True},
                  "revision": {"state": "in-sync"}, "repo": {"dirty": 0, "unpushed": 0}},
            "b": {"container": {"state": "running"}, "health": {"probed": True, "ok": False, "error": "Timeout"},
                  "revision": {"state": "behind", "commits_ahead": 3}, "repo": {"dirty": 2, "unpushed": 0}},
            "c": {"container": {"state": "exited"}, "health": {"probed": False}, "repo": {}},
         },
         "backups": {"databases": {"v": {"age_hours": 19.0, "stale": False}},
                     "offsite": {"age_hours": 0.1, "checks": [{"name": "Archive", "ok": False, "detail": "STALE"},
                                                                {"name": "Dumps", "ok": True, "detail": "fine"}]}},
         "credits": {"providers": [
             {"name": "OpenRouter", "remaining": 6.98, "total": 30, "unit": "USD", "state": "good"},
             {"name": "ElevenLabs", "remaining": 5439, "total": 10000, "unit": "characters", "state": "good"}]}},
         "slow": {"tests": {"a": {"ran": True, "passed": 10, "failed": 0}}, "packages": {"a": {"checked": True, "count": 2}}}}
    s.update(over)
    return s


class Pages(unittest.TestCase):
    def test_app_verdicts(self):
        apps = snap()["fast"]["apps"]
        self.assertIsNone(build.app_problem(apps["a"]))
        self.assertEqual(build.app_problem(apps["b"])[0], "warn")   # busy, not down
        self.assertEqual(build.app_problem(apps["c"]), ("bad", "exited"))

    def test_home_reports_each_problem_and_colours_the_worst(self):
        h = build.home(snap(), {}, NOW)
        tiles = {t["title"]: t for t in h["tiles"]}
        self.assertEqual(tiles["SERVICES"]["big"], "1/3")
        self.assertEqual(tiles["SERVICES"]["tone"], "bad")
        self.assertEqual(tiles["BACKUPS"]["tone"], "bad")       # a failing offsite check is never "OK"
        self.assertEqual(tiles["BACKUPS"]["big"], "CHECK")
        self.assertIn("3 behind", json.dumps(tiles["CODE DRIFT"]))

    def test_everything_fine_is_green(self):
        s = snap()
        s["fast"]["apps"] = {"a": s["fast"]["apps"]["a"]}
        s["fast"]["backups"]["offsite"]["checks"] = [{"name": "x", "ok": True, "detail": ""}]
        t = {x["title"]: x for x in build.home(s, {}, NOW)["tiles"]}
        self.assertEqual((t["SERVICES"]["tone"], t["BACKUPS"]["tone"], t["BACKUPS"]["big"]), ("good", "good", "OK"))

    def test_missing_data_is_not_reassurance(self):
        t = {x["title"]: x for x in build.home({}, {}, NOW)["tiles"]}
        self.assertEqual(t["SERVICES"]["tone"], "warn")
        self.assertEqual(t["AI CREDITS"]["tone"], "warn")
        self.assertEqual(t["BACKUPS"]["big"], "CHECK")

    def test_low_credit_is_red_and_bar_is_the_remaining_share(self):
        s = snap()
        s["fast"]["credits"]["providers"][0]["state"] = "low"
        tone, lines, _ = build.credits_view(s)
        self.assertEqual(tone, "bad")
        self.assertAlmostEqual(lines[0][2], 0.23, places=2)

    def test_ascii_only_and_fits_the_panel(self):
        s = snap()
        s["fast"]["apps"]["æøñ—x"] = s["fast"]["apps"]["c"]
        for doc in build.nightly(s, {}, NOW, 40).values():
            self.assertTrue(json.dumps(doc, ensure_ascii=False).isascii())
            for t in doc["tiles"]:
                x, y, w, h = t["r"]
                self.assertTrue(x >= 0 and y >= 34 and x + w <= 800 and y + h <= 460, t["title"])

    def test_history_keeps_one_row_per_day_and_feeds_the_sparkline(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "h.json"
            for day in ("2026-12-27", "2026-12-28", "2026-12-29", "2026-12-29"):
                hist = build.record_credits(snap(), p, day)
            self.assertEqual(len(hist), 3)
            self.assertEqual(len(build.series(hist, "OpenRouter")), 3)
            t = {x["title"]: x for x in build.home(snap(), hist, NOW)["tiles"]}
            self.assertIn("spark", t["AI CREDITS"])
            self.assertNotIn("spark", {x["title"]: x for x in build.home(snap(), {}, NOW)["tiles"]}["AI CREDITS"])


class Wording(unittest.TestCase):
    def test_plain_detail(self):
        raw = "15 archive(s); newest m920q-2026.tar.gz, 4125.6 MB, 236.8 h old; STALE: the newest backup is older than 26 hours"
        self.assertEqual(build.plain_detail(raw, False), "newest copy 237h old - STALE")
        self.assertEqual(build.plain_detail("success", True), "ran fine")
        self.assertEqual(build.plain_detail("success", False), "did not succeed")
        self.assertEqual(build.plain_detail("x" * 90, True), "x" * 40)

    def test_backup_detail_page_is_short_enough_to_read(self):
        s = snap()
        s["fast"]["backups"]["offsite"]["checks"][0]["detail"] = "n; 236.8 h old; STALE: old"
        page = build.backups_detail(s, NOW)
        self.assertIn("newest copy 237h old - STALE", json.dumps(page))


class Vault(unittest.TestCase):
    def test_vault_doctor_line_reads_the_real_report_fields(self):
        s = snap()
        s["fast"]["vault_health"] = {"duplicate_key_notes": [], "near_duplicate_groups": [1, 2], "stubs": [], "human_owned_stubs": []}
        self.assertIn("2 near-duplicates", json.dumps(build.outlook(s, NOW)))
        s["fast"]["vault_health"] = {"duplicate_key_notes": [], "near_duplicate_groups": [], "stubs": [], "human_owned_stubs": []}
        self.assertIn("all clean", json.dumps(build.outlook(s, NOW)))


class Security(unittest.TestCase):
    KEV = {"vulnerabilities": [{"cveID": "CVE-1", "vendorProject": "V", "product": "P", "dateAdded": "2026-12-29"},
                               {"cveID": "CVE-0", "vendorProject": "V", "product": "Old", "dateAdded": "2026-11-01"}]}

    @staticmethod
    def nvd(*scores):
        vulns = []
        for i, sc in enumerate(scores):
            m = {"cvssMetricV31": [{"cvssData": {"baseScore": sc}}]} if sc is not None else {}
            vulns.append({"cve": {"id": f"CVE-2026-{i}", "metrics": m}})
        return {"vulnerabilities": vulns}

    def fetch_for(self, nvd):
        return lambda url: self.KEV if "cisa.gov" in url else nvd

    def test_collect_keeps_only_new_kev_and_scored_7_plus(self):
        got = security.collect(["Traefik"], datetime(2026, 12, 30, 4, 30), fetch=self.fetch_for(self.nvd(9.8, 5.0, None)),
                               pause=0)
        self.assertEqual([(k["id"], k["mine"]) for k in got["kev"]], [("CVE-1", False)])
        self.assertEqual([(h["id"], h["score"]) for h in got["watch"]], [("CVE-2026-0", 9.8)])
        self.assertEqual(got["unscored"], 1)

    def test_a_failed_source_is_unknown_not_empty(self):
        def fetch(url):
            if "cisa.gov" in url:
                raise OSError("down")
            return self.nvd()
        got = security.collect(["Traefik"], datetime(2026, 12, 30), fetch=fetch, pause=0)
        self.assertIsNone(got["kev"])
        self.assertEqual(got["watch"], [])          # NVD answered: genuinely nothing
        got = security.collect(["Traefik"], datetime(2026, 12, 30), fetch=lambda u: 1 / 0, pause=0)
        self.assertIsNone(got["watch"])
        self.assertEqual(len(got["errors"]), 2)

    def test_kev_is_mine_only_when_it_names_something_on_the_watchlist(self):
        feed = {"vulnerabilities": [
            {"cveID": "A", "vendorProject": "Traefik Labs", "product": "Traefik", "dateAdded": "2026-12-29"},
            {"cveID": "B", "vendorProject": "Fortinet", "product": "FortiOS", "dateAdded": "2026-12-29"}]}
        got = security.kev_new(feed, datetime(2026, 12, 30), ["Traefik"])
        self.assertEqual([(k["id"], k["mine"]) for k in got], [("A", True), ("B", False)])

    def test_watchlist_ignores_comments(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "w.txt"
            p.write_text("# c\nTraefik  # inline\n\nOllama\n")
            self.assertEqual(security.read_watchlist(p), ["Traefik", "Ollama"])

    def test_view_tones(self):
        now = datetime.now().astimezone()
        ok = {"checked_at": now.isoformat(), "kev": [], "watch": [], "unscored": 0}
        self.assertEqual(build.security_view(ok, now)[0], "good")
        other = {"id": "C", "vendor": "v", "product": "p", "mine": False}
        self.assertEqual(build.security_view({**ok, "kev": [other]}, now)[0], "good")    # exploited, but not ours
        self.assertEqual(build.security_view({**ok, "kev": [{**other, "mine": True}]}, now)[0], "warn")
        self.assertEqual(build.security_view({**ok, "watch": [{"id": "C", "score": 9.8, "keyword": "k"}]}, now)[0], "bad")
        self.assertEqual(build.security_view({**ok, "kev": None}, now)[0], "warn")      # could not ask
        self.assertEqual(build.security_view(None, now)[0], "warn")                       # never asked
        old = {**ok, "checked_at": (now.replace(year=now.year - 1)).isoformat()}
        self.assertEqual(build.security_view(old, now)[0], "warn")                        # asked, long ago

    def test_home_strip_carries_the_summary(self):
        now = datetime.now().astimezone()
        sec = {"checked_at": now.isoformat(), "kev": [{"id": "C", "vendor": "v", "product": "p", "mine": True}, {"id": "D", "vendor": "v", "product": "q", "mine": False}], "watch": [], "unscored": 0}
        strip = build.home(snap(), {}, NOW, sec)["tiles"][-1]
        self.assertIn("security: 1 on your stack, 2 KEV new", json.dumps(strip))


class Live(unittest.TestCase):
    STATES = [
        {"entity_id": "light.a", "state": "unavailable", "attributes": {"friendly_name": "Hall"}},
        {"entity_id": "sensor.b", "state": "7", "attributes": {"device_class": "battery", "friendly_name": "Door"}},
        {"entity_id": "sensor.c", "state": "80", "attributes": {"device_class": "battery"}},
        {"entity_id": "sensor.d", "state": "unknown", "attributes": {"device_class": "battery"}},
    ]

    def test_ha(self):
        d = live.home_assistant("http://ha", "t", NOW, fetch=lambda *a, **k: self.STATES)
        t = {x["title"]: x for x in d["tiles"]}
        self.assertEqual((t["UNAVAILABLE"]["big"], t["LOW BATTERY"]["big"]), ("1", "1"))
        self.assertIn("Door  7%", json.dumps(t["LOW BATTERY"]))

    def test_ha_down_or_unconfigured_says_so(self):
        def boom(*a, **k): raise OSError("refused")
        self.assertEqual(live.home_assistant("http://ha", "t", NOW, fetch=boom)["tiles"][0]["big"], "DOWN")
        self.assertEqual(live.home_assistant(None, None, NOW)["tiles"][0]["tone"], "warn")

    def test_servers_lists_problems_first(self):
        net = live.network_lines("example.com", "10.0.0.1", None, resolve=lambda h: "1", tcp=lambda *a: True,
                                 days=lambda h: 5)
        d = live.servers(snap(), net, NOW)
        apps = d["tiles"][0]
        self.assertEqual(apps["lines"][-2][1], "good")
        self.assertIn("container", apps["lines"][-1][0])   # says how old container state is
        self.assertEqual(d["tiles"][1]["tone"], "bad")             # cert 5 days from expiry

    def test_dns_failure_is_red(self):
        def nope(h): raise OSError
        out = live.network_lines("example.com", None, None, resolve=nope, tcp=lambda *a: True, days=lambda h: 50)
        self.assertEqual(out[0][1], "bad")


if __name__ == "__main__":
    unittest.main()
