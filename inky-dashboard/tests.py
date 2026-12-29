"""python3 -m unittest tests -v  (stdlib only)"""
import json, tempfile, unittest
from datetime import datetime
from pathlib import Path

import build, live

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
        self.assertEqual(apps["lines"][-1][1], "good")
        self.assertEqual(d["tiles"][1]["tone"], "bad")             # cert 5 days from expiry

    def test_dns_failure_is_red(self):
        def nope(h): raise OSError
        out = live.network_lines("example.com", None, None, resolve=nope, tcp=lambda *a: True, days=lambda h: 50)
        self.assertEqual(out[0][1], "bad")


if __name__ == "__main__":
    unittest.main()
