import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import llm_client
import manager

HERE = Path(__file__).parent


def serve(store):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), manager.make_handler(store))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def call(url, method="GET", body=None, headers=None):
    req = Request(url, method=method, data=json.dumps(body).encode() if body is not None else None, headers=headers or {})
    try:
        with urlopen(req) as r:
            return r.status, json.load(r)
    except HTTPError as e:
        return e.code, json.load(e)


class Seed(unittest.TestCase):
    def test_every_assignment_points_at_a_real_profile_and_validates(self):
        seed = json.loads((HERE / "seed.json").read_text())
        for name, p in seed["profiles"].items():
            manager.check_profile(name, p)
        for a in seed["assignments"].values():
            self.assertIn(a["profile"], seed["profiles"])


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = manager.Store(Path(self.tmp.name) / "state.json", HERE / "seed.json")
        self.srv, self.url = serve(self.store)
        self.via = {"X-Forwarded-Host": "llm.example"}

    def tearDown(self):
        self.srv.shutdown()
        self.tmp.cleanup()

    def test_resolve_and_unassigned(self):
        code, r = call(f"{self.url}/v1/resolve?app=security-digest/news&task=digest")
        self.assertEqual((code, r["profile"]), (200, "light-json"))
        self.assertEqual(call(f"{self.url}/v1/resolve?app=x&task=y")[0], 404)

    def test_writes_need_the_gated_hostname(self):
        body = {"app": "a", "task": "t", "profile": "asr"}
        self.assertEqual(call(f"{self.url}/v1/assignments", "PUT", body)[0], 403)
        self.assertEqual(call(f"{self.url}/v1/assignments", "PUT", body, self.via)[0], 200)

    def test_change_a_profile_changes_every_task_using_it(self):
        p = self.store.snapshot()["profiles"]["light-json"]
        p["chain"] = [{"provider": "openrouter", "model": "vendor/new"}]
        self.assertEqual(call(f"{self.url}/v1/profiles/light-json", "PUT", p, self.via)[0], 200)
        for inst in ("news", "security"):
            _, r = call(f"{self.url}/v1/resolve?app=security-digest/{inst}&task=digest")
            self.assertEqual(r["chain"][0]["model"], "vendor/new")

    def test_validation_and_guarded_delete(self):
        bad = {"kind": "llm", "tier": "light", "chain": [{"provider": "nope", "model": "x"}]}
        self.assertEqual(call(f"{self.url}/v1/profiles/p1", "PUT", bad, self.via)[0], 400)
        self.assertEqual(call(f"{self.url}/v1/assignments", "PUT", {"app": "a", "task": "t", "profile": "ghost"}, self.via)[0], 400)
        self.assertEqual(call(f"{self.url}/v1/profiles/light-json", "DELETE", headers=self.via)[0], 400)  # in use

    def test_state_survives_a_restart_and_seed_is_not_reapplied(self):
        call(f"{self.url}/v1/assignments", "PUT", {"app": "a", "task": "t", "profile": "asr"}, self.via)
        again = manager.Store(Path(self.tmp.name) / "state.json", HERE / "seed.json")
        self.assertIn("a|t", again.state["assignments"])


class Client(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = manager.Store(Path(self.tmp.name) / "state.json", HERE / "seed.json")
        self.srv, self.url = serve(self.store)
        self.cache = Path(self.tmp.name) / "cache"

    def tearDown(self):
        self.tmp.cleanup()

    def ask(self, url=None):
        return llm_client.resolve("security-digest/news", "digest", self.cache, url if url is not None else self.url, timeout=1)

    def test_manager_then_cache_then_nothing(self):
        r = self.ask()
        self.assertEqual((r["source"], r["chain"][0]["model"]), ("manager", "mistralai/mistral-small-3.2-24b-instruct"))
        self.srv.shutdown()
        self.srv.server_close()
        r = self.ask()
        self.assertEqual((r["source"], r["chain"][0]["model"]), ("cache", "mistralai/mistral-small-3.2-24b-instruct"))
        self.assertIsNone(llm_client.resolve("other/app", "task", self.cache, self.url, timeout=1))

    def test_no_url_and_corrupt_cache_both_mean_use_local_config(self):
        self.srv.shutdown()
        self.assertIsNone(self.ask(url=""))
        self.cache.mkdir()
        llm_client._cache_file(self.cache, "security-digest/news", "digest").write_text("{not json")
        self.assertIsNone(self.ask(url=""))

    def test_removing_an_assignment_beats_a_stale_cache(self):
        self.ask()
        self.store.delete_assignment("security-digest/news", "digest")
        self.assertIsNone(self.ask())
        self.srv.shutdown()


if __name__ == "__main__":
    unittest.main()
