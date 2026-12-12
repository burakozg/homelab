# Consolidating the model profiles — what was decided and applied

**Status: applied to the registry and to the apps' code and config in December 2026;
the apps themselves take it when they are next deployed.** Until an app is deployed
it still runs the models in the config it was deployed with.

The registry used to mirror what each app did on its own: 16 profiles for 19 tasks,
many of them the same kind of work on different models. It is now 11 profiles.

## Decisions

1. **No Gemini model as a primary anywhere.** Gemini stays only as a later fallback in
   `summarize`, `summarize-bulk` and `vision`. (`gemini-2.5-flash` was retired under us
   in December 2026; closed weights can be withdrawn.)
2. **podcast-digest's Anthropic fallbacks were removed** (`claude-haiku-4.5` on
   `tier0`, `claude-sonnet-5` on `tier1`), from its stored console settings. Those
   tiers now have no fallback at all, because the manager's chain beyond the primary is
   not applied there. What was removed is recorded under "Rolling back".
3. **Quality over cost for the light tier.**
4. **Speech-to-text is managed centrally** (model names only).

## The profiles now

| Profile | Chain | Tasks |
|---|---|---|
| `light-json` | mistral-small-3.2 → qwen3.7-flash (`max_tokens` 4096) | podcast triage, both security-digest instances, shortlist extract, vault-ask rerank |
| `summarize-bulk` | qwen3.7-flash → gemini-3.6-flash | intake chunk summaries |
| `summarize` | qwen3.8-27b → gemini-3.6-flash | podcast summary, intake final summary |
| `answer` | qwen3.7-plus → kimi-k2.5 | vault-ask answers |
| `chat-reason` | kimi-k2.5 → qwen3.7-plus | shortlist chat |
| `agent-reason` | deepseek-v4-pro | taster research and reasoning |
| `vision` | qwen3-vl-235b → gemini-3.6-flash | intake scanned PDFs, taster photos |
| `asr` | Systran/faster-whisper-small.en | podcast and intake speech-to-text |
| `asr-accurate` | large-v3 | intake accuracy tier |
| `embed`, `tts` | bge-m3, kokoro | unchanged, not consumed (see below) |

## What actually changes model, once each app is deployed

| App / task | Before | After |
|---|---|---|
| security-digest (both instances) | qwen3.7-flash | mistral-small-3.2 |
| podcast-digest triage | llama-3.1-8b | mistral-small-3.2 |
| shortlist extract | mistral-small-3.2 → qwen3.5-flash | mistral-small-3.2 → qwen3.7-flash |
| vault-ask rerank | gemini-2.5-flash-lite | mistral-small-3.2 |
| vault-ask answers | gemini-3.6-flash | qwen3.7-plus |
| intake chunk summaries | gemini-3.6-flash → qwen3.7-flash | qwen3.7-flash → gemini-3.6-flash |
| intake scanned PDFs | gemini-3.6-flash | qwen3-vl-235b → gemini-3.6-flash |
| podcast speech model | `large-v3-turbo` in config, but `small.en` in the console override that really ran | `small.en` (registry now says what runs) |

Unchanged: podcast summary, intake final summary, shortlist chat, taster (all three
roles), and every ASR model that was actually running.

## Left alone, and why

- **The `reason` merge (`chat-reason` + `agent-reason`) was not applied.** Both are
  tool-loop work, but shortlist is tuned on kimi and taster's prompts and effort
  settings on deepseek; merging moves one of them. Revisit once the chat-quality
  question has an answer.
- **Embedding and text-to-speech** are not consumed from the registry: changing the
  embedding model means re-indexing the vault, and the TTS server is not a model
  choice yet.
- **Reasoning switches** (`reasoning: false` for the qwen hybrids, `max_tokens`,
  `extra_params`) still live in each app's own config. The apps that moved onto a qwen
  model already carry them: security-digest keeps `llm.reasoning: false`, podcast
  keeps `extra_body.reasoning.enabled: false` on its tier.

## What to watch after the apps are deployed

These are untested substitutions, chosen on the apps' own notes, not measured here:

- **security-digest on mistral-small-3.2.** Its previous model was picked by its own
  A/B runs. Compare the category split and excluded count on the first digests.
- **vault-ask answers on qwen3.7-plus** and **rerank on mistral-small-3.2.** Ask a few
  questions you know the answer to; rerank affects which notes the answer sees.
- **Scanned PDFs on qwen3-vl-235b.** A much larger model than before for page
  reading; watch cost and latency.
- **podcast tiers with no fallback.** If OpenRouter has trouble with one model, the
  stage defers until it recovers.
- **The speech model name must match the speech server (`speaches`).** A mismatch
  404s silently. Change the registry and the server together.

## Rolling back

- **A model choice:** reassign the task to another profile, or edit the profile, on the
  admin page. Takes effect when the app restarts (taster: within a minute).
- **The podcast Anthropic fallbacks:** re-add them from the console's LLM section (or by
  editing the `control:settings` document in the `podcast_agent` database), then restart
  the app. What was removed, both on `openrouter`, `allow_cloud_fallback` unchanged:
  `tier0` fallback `anthropic/claude-haiku-4.5` (`temperature` 0.0, `max_tokens` 900) and
  `tier1` fallback `anthropic/claude-sonnet-5` (`temperature` 0.2, `max_tokens` 2000).
- **Everything:** deleting the assignment makes an app use its own `config.yaml` again
  (the registry answers 404 and the client does not resurrect a stale cache).
