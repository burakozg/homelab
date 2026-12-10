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

Wired up, each reading the registry where it picks its model (the app's own
config is the fallback, and the registry outranks that app's console overrides):

| app | tasks it takes from the manager | still its own config |
|---|---|---|
| security-digest | `digest` (both instances) | |
| podcast-digest | `triage`, `summary` (primary model only) | speech-to-text, text-to-speech |
| intake-digest | `chunk-summary`, `final-summary`, `scanned-pdf` (whole chain) | speech-to-text |
| shortlist | `chat`, `extract` (whole chains, with `max_tokens`) | |
| vault-ask | `answer`, `rerank` | `embed`: changing it means re-indexing the whole vault |
| taster | `photo`, `research`, `reasoning` | |

Speech-to-text and text-to-speech stay local because they are tied to what the
host can run, not to a price or quality choice. All apps except taster read the
registry at start-up and need a restart to pick up a change; taster re-asks every
minute. taster's worker is deliberately isolated from the shared network, so
`taster-admin` keeps the answers fresh on disk for it.

`./vendor-check.sh` reports drift in the vendored `llm_client.py` copies.

## Pieces

| | |
|---|---|
| `manager.py` | the service and its API (stdlib only), documented in its docstring |
| `admin.html` | the admin page, reached at the manager's hostname behind the shared login |
| `seed.json` | initial profiles and task assignments |
| `llm_client.py` | the client apps vendor |
| `./deploy`, `traefik-routes.example.yml` | same contract as the other projects |
| `vendor-check.sh` | drift check for the copies of `llm_client.py` |

Reads are open on `homelab-internal`; writes are refused unless the request came
through Traefik (it sets `X-Forwarded-Host`, and the login sits in front).

`python3 tests.py` runs the tests.

## Limits

- Per-model parameters beyond `max_tokens` and `temperature` (reasoning switches,
  `extra_params`) stay in each app's config, which is why podcast-digest takes only
  the primary model and keeps its own tuning.
- The tasks are mapped by name (`app`, `task`); a new app needs an entry on the
  admin page and a few lines where it picks its model.
