#!/usr/bin/env python3
"""LLM manager: one place that says which model each kind of AI work uses.

Apps do not name models. They name a *task* (`security-digest/news` + `digest`)
and the manager maps it to a *profile* — a kind of work at a complexity tier
with an ordered model chain. Changing a model for every app that does that kind
of work is one edit here.

The manager is a registry, not a proxy: it answers "which model?" and never sees
a prompt. Apps keep calling OpenRouter / Ollama themselves, so if this service is
down nothing stops; clients (llm_client.py) fall back to the last answer they
cached, then to their own config.yaml.

    GET  /healthz
    GET  /v1/resolve?app=A&task=T   → profile + chain, 404 when unassigned
    GET  /v1/state                  → everything (profiles, assignments, last seen)
    PUT  /v1/profiles/<name>        create or replace a profile        } writes need
    DELETE /v1/profiles/<name>      only when nothing is assigned to it } X-Forwarded-Host
    PUT  /v1/assignments            {app, task, profile, note?}         } i.e. arrive
    DELETE /v1/assignments?app&task                                     } via Traefik
    GET  /                          admin page

Writes are refused unless the request came through Traefik (which sets
X-Forwarded-Host, and puts the shared login in front). Reads are open to the
internal network, like the Ollama and Kokoro services. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", HERE / "data"))
PORT = int(os.environ.get("PORT", "8080"))

KINDS = {"llm", "vision", "embedding", "asr", "tts"}
TIERS = {"light", "standard", "heavy"}
PROVIDERS = {"openrouter", "ollama", "mistral", "local"}
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
_MODEL = re.compile(r"^[\w./:@-]{1,200}$")
_APP = re.compile(r"^[\w./-]{1,80}$")


class Invalid(ValueError):
    pass


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def check_profile(name: str, body: object) -> dict:
    if not _NAME.match(name):
        raise Invalid("profile name: lowercase letters, digits and dashes")
    if not isinstance(body, dict):
        raise Invalid("profile must be an object")
    kind, tier = body.get("kind"), body.get("tier")
    if kind not in KINDS:
        raise Invalid(f"kind must be one of {sorted(KINDS)}")
    if tier not in TIERS:
        raise Invalid(f"tier must be one of {sorted(TIERS)}")
    chain = body.get("chain")
    if not isinstance(chain, list) or not 1 <= len(chain) <= 6:
        raise Invalid("chain must hold 1 to 6 models")
    clean = []
    for step in chain:
        if not isinstance(step, dict):
            raise Invalid("each chain step is an object")
        provider, model = step.get("provider"), step.get("model")
        if provider not in PROVIDERS:
            raise Invalid(f"provider must be one of {sorted(PROVIDERS)}")
        if not isinstance(model, str) or not _MODEL.match(model):
            raise Invalid(f"bad model id: {model!r}")
        params = step.get("params") or {}
        if not isinstance(params, dict) or len(json.dumps(params)) > 2000:
            raise Invalid("params must be a small object")
        clean.append({"provider": provider, "model": model, **({"params": params} if params else {})})
    return {"kind": kind, "tier": tier, "description": str(body.get("description", ""))[:300], "chain": clean}


class Store:
    """The whole registry in one JSON file, rewritten atomically on every change."""

    def __init__(self, path: Path, seed: Path):
        self.path, self.lock = path, threading.Lock()
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            self.state = json.loads(seed.read_text())
            self.state.update(version=1, updated=now(), seen={})
            self._save()
        else:
            self.state = json.loads(path.read_text())
            self.state.setdefault("seen", {})

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2, sort_keys=True) + "\n")
        tmp.replace(self.path)

    def _bump(self) -> None:
        self.state["version"] += 1
        self.state["updated"] = now()
        self._save()

    def resolve(self, app: str, task: str) -> dict | None:
        with self.lock:
            a = self.state["assignments"].get(f"{app}|{task}")
            if not a:
                return None
            p = self.state["profiles"][a["profile"]]
            self.state["seen"][f"{app}|{task}"] = now()
            # Last-seen is telemetry: kept in memory, flushed with the next real change.
            return {"app": app, "task": task, "profile": a["profile"], "kind": p["kind"],
                    "tier": p["tier"], "chain": p["chain"], "version": self.state["version"]}

    def snapshot(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.state))

    def put_profile(self, name: str, body: object) -> None:
        clean = check_profile(name, body)
        with self.lock:
            self.state["profiles"][name] = clean
            self._bump()

    def delete_profile(self, name: str) -> None:
        with self.lock:
            if name not in self.state["profiles"]:
                raise KeyError(name)
            users = [k for k, a in self.state["assignments"].items() if a["profile"] == name]
            if users:
                raise Invalid(f"still assigned to: {', '.join(users)}")
            del self.state["profiles"][name]
            self._bump()

    def put_assignment(self, body: object) -> None:
        if not isinstance(body, dict):
            raise Invalid("assignment must be an object")
        app, task, profile = body.get("app"), body.get("task"), body.get("profile")
        if not all(isinstance(x, str) and _APP.match(x) for x in (app, task)):
            raise Invalid("app and task: letters, digits, . / _ -")
        with self.lock:
            if profile not in self.state["profiles"]:
                raise Invalid(f"no such profile: {profile!r}")
            self.state["assignments"][f"{app}|{task}"] = {
                "app": app, "task": task, "profile": profile, "note": str(body.get("note", ""))[:300]}
            self._bump()

    def delete_assignment(self, app: str, task: str) -> None:
        with self.lock:
            if self.state["assignments"].pop(f"{app}|{task}", None) is None:
                raise KeyError(f"{app}|{task}")
            self.state["seen"].pop(f"{app}|{task}", None)
            self._bump()


def make_handler(store: Store):
    class H(BaseHTTPRequestHandler):
        server_version = "llm-manager"

        def log_message(self, fmt, *args):  # one line per request, no client noise
            print(f"{self.command} {self.path} -> {args[1] if len(args) > 1 else ''}", flush=True)

        def _send(self, code: int, body: object, ctype="application/json") -> None:
            raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _body(self) -> object:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 20000:
                raise Invalid("body too large")
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError as exc:
                raise Invalid(f"not JSON: {exc}") from exc

        def _guard(self, fn) -> None:
            try:
                fn()
            except Invalid as exc:
                self._send(400, {"error": str(exc)})
            except KeyError as exc:
                self._send(404, {"error": f"not found: {exc.args[0]}"})

        def _writable(self) -> bool:
            if self.headers.get("X-Forwarded-Host"):
                return True
            self._send(403, {"error": "writes go through the login-gated hostname"})
            return False

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/healthz":
                self._send(200, {"ok": True, "version": store.state["version"]})
            elif u.path == "/v1/resolve":
                r = store.resolve(q.get("app", ""), q.get("task", ""))
                self._send(200, r) if r else self._send(404, {"error": "no assignment"})
            elif u.path == "/v1/state":
                self._send(200, store.snapshot())
            elif u.path == "/":
                self._send(200, (HERE / "admin.html").read_text(), "text/html; charset=utf-8")
            else:
                self._send(404, {"error": "not found"})

        def do_PUT(self):
            if not self._writable():
                return
            u = urlparse(self.path)
            if u.path.startswith("/v1/profiles/"):
                self._guard(lambda: (store.put_profile(unquote(u.path[13:]), self._body()), self._send(200, {"ok": True})))
            elif u.path == "/v1/assignments":
                self._guard(lambda: (store.put_assignment(self._body()), self._send(200, {"ok": True})))
            else:
                self._send(404, {"error": "not found"})

        def do_DELETE(self):
            if not self._writable():
                return
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path.startswith("/v1/profiles/"):
                self._guard(lambda: (store.delete_profile(unquote(u.path[13:])), self._send(200, {"ok": True})))
            elif u.path == "/v1/assignments":
                self._guard(lambda: (store.delete_assignment(q.get("app", ""), q.get("task", "")), self._send(200, {"ok": True})))
            else:
                self._send(404, {"error": "not found"})

    return H


def main() -> None:
    store = Store(DATA_DIR / "state.json", HERE / "seed.json")
    print(f"llm-manager: {len(store.state['profiles'])} profiles, "
          f"{len(store.state['assignments'])} assignments, listening on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), make_handler(store)).serve_forever()


if __name__ == "__main__":
    main()
