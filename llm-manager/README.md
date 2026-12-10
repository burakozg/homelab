# LLM manager

One place that says which model each kind of AI work uses, so a model is
swapped once instead of in every app's `config.yaml`.

Apps name a **task** (`security-digest/news` + `digest`). The manager maps it to
a **profile**: a kind of work (`llm`, `vision`, `embedding`, `asr`, `tts`) at a
complexity tier (`light`, `standard`, `heavy`) with an ordered model chain, first
one preferred. Seeded from what the apps used when this was written
(`seed.json`); after that the registry is `data/state.json` on the server and the
admin page is where it changes.

It is a registry, not a proxy. It never sees a prompt; apps still call
OpenRouter or Ollama themselves, so nothing stops if it goes down.

## When it is unreachable

`llm_client.resolve()` (vendored into each app, stdlib only) goes: manager's
answer, then the last answer cached on disk, then `None`, and the app keeps the
model from its own `config.yaml`. A task the manager has deliberately left
unassigned (404) is not resurrected from a stale cache.

## Using it from an app

1. Copy `llm_client.py` into the app. Set `LLM_MANAGER_URL=http://llm-manager:8080`
   (the app must be on `homelab-internal`).
2. Where the app picks its model: `resolve(app, task, cache_dir)`; use
   `chain[0]`, keep your own config as the fallback.
3. Assign the task on the admin page (or it is already in `seed.json`).
   “Last asked” there shows which tasks are actually being fetched.

Piloted in `security-digest` (`llm.manager` in each instance's `config.yaml`,
read in `fetcher.load_config`). The registry outranks that app's own
`llm_overrides.yaml`. Every other task is mapped but still reads its own config,
shown as “own config” in the governance Models tab.

## Pieces

| | |
|---|---|
| `manager.py` | the service and its API (stdlib only), documented in its docstring |
| `admin.html` | the admin page, reached at the manager's hostname behind the shared login |
| `seed.json` | initial profiles and task assignments |
| `llm_client.py` | the client apps vendor |
| `./deploy`, `traefik-routes.example.yml` | same contract as the other projects |

Reads are open on `homelab-internal`; writes are refused unless the request came
through Traefik (it sets `X-Forwarded-Host`, and the login sits in front).

`python3 tests.py` runs the tests.

## Not done yet

- Only security-digest reads from it; the other apps' tasks are mapped but not wired.
- Only the first model of a chain is used by the pilot; fallback inside a call
  stays with the app.
- `vendor-check.sh` does not yet watch the vendored `llm_client.py` for drift.
