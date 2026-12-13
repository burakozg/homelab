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
| podcast-digest | `triage`, `summary`, `transcribe` (primary model only; the model name for speech) | text-to-speech |
| intake-digest | `chunk-summary`, `final-summary`, `scanned-pdf` (whole chain), `transcribe`, `transcribe-accurate` (model names) | |
| shortlist | `chat`, `extract` (whole chains, with `max_tokens`) | |
| vault-ask | `answer`, `rerank` | `embed`: changing it means re-indexing the whole vault |
| taster | `photo`, `research`, `reasoning` | |

Text-to-speech and vault-ask's embedding stay local: the first is not a model choice
yet, the second means re-indexing the vault. Speech-to-text *names* are managed, but
they must match what the speech server (`speaches`) has loaded, or it 404s silently:
change the registry and the server together. All apps except taster read the
registry at start-up and need a restart to pick up a change; taster re-asks every
minute. taster's worker is deliberately isolated from the shared network, so
`taster-admin` keeps the answers fresh on disk for it.

`./vendor-check.sh` reports drift in the vendored `llm_client.py` copies.

## Pieces

| | |
|---|---|
| `manager.py` | the service and its API (stdlib only), documented in its docstring |
| `admin.html` | the admin page, served at `/llm` on the Governance site, behind the shared login |
| `seed.json` | initial profiles and task assignments |
| `llm_client.py` | the client apps vendor |
| `./deploy` | same contract as the other projects |
| `vendor-check.sh` | drift check for the copies of `llm_client.py` |

Reads are open on `homelab-internal`; writes are refused unless the request came
through Governance's nginx (it sets `X-Forwarded-Host`, and the login sits in front). There is no hostname of its own.

`python3 tests.py` runs the tests.

## Operating it

- **Change a model:** admin page, edit the profile's lines (first line wins), save.
  Every task using that profile moves. Apps read at start-up, so restart them to
  pick it up (taster re-asks every minute).
- **A model is retired upstream:** replace it in the profile once. Find what
  still names it with the governance Models page, which lists every configured
  model and flags any the hardware table does not know.
- **`seed.json` is only read the first time.** The live registry is
  `/share/Container/llm-manager/data/state.json`; editing the seed later changes
  nothing there (it did bite once: the seed still named a retired model after the
  apps had moved on). Edit the admin page, and keep the seed roughly in step for
  a rebuild from scratch.
- **Wiring in a new app:** add a task on the admin page, copy `llm_client.py` in,
  add it to `vendor-check.sh`, give the container `LLM_MANAGER_URL` and
  `homelab-internal`, and read it where the app picks its model. The existing
  apps are the patterns: pydantic settings source (vault-ask, podcast-digest,
  intake-digest, shortlist), a loader step (security-digest), a lookup function
  with a short cache (taster).
- **Backup/restore:** `state.json` is in the nightly server archive; restoring is
  putting the file back and restarting the container. Lose it entirely and the
  container re-seeds from `seed.json`.
- **Writes from a shell** (the admin page is the normal way): from inside the
  container, `PUT /v1/profiles/<name>` or `/v1/assignments` with any
  `X-Forwarded-Host` header.
- **Rejected on purpose:** a profile still assigned to a task cannot be deleted;
  an unassigned task answers 404, and clients then keep their own config (a stale
  cache does not bring it back).

## Consolidating profiles

The profiles started as a mirror of what each app did on its own. [`CONSOLIDATION.md`](CONSOLIDATION.md)
records the December 2026 consolidation (16 profiles to 11, no Gemini primary,
speech models managed): what was decided, what changes model when each app is
deployed, what was deliberately left alone, and how to roll back.

## Limits

- Per-model parameters beyond `max_tokens` and `temperature` (reasoning switches,
  `extra_params`) stay in each app's config, which is why podcast-digest takes only
  the primary model and keeps its own tuning.
- The tasks are mapped by name (`app`, `task`); a new app needs an entry on the
  admin page and a few lines where it picks its model.
