# Homelab

Infrastructure notes and a map of the self-hosted services running on one
small Docker server at home. Each service below is independently
developed and has its own repo — this one exists because several unrelated
projects converged on the same handful of solutions to the same handful of
problems, and that's worth writing down once instead of many times.

Almost nothing here is a deploy target: there's no shared code and no CI. It's
a reference doc plus a directory — with a few exceptions: [`governance/`](governance/),
a small static site (status, architecture, models) served behind the central
login, [`llm-manager/`](llm-manager/), the registry that says which model each
kind of AI work uses, and [`inky-dashboard/`](inky-dashboard/), the e-ink desk
dashboard (built here, deployed with [`nas-jobs/`](nas-jobs/)). The reverse proxy, voice services, Home Assistant and the server's own
setup also keep their files here ([`traefik/`](traefik/), [`wyoming/`](wyoming/),
[`homeassistant/`](homeassistant/), [`server/`](server/), [`m920q-backup/`](m920q-backup/)).

## Projects

| Project | What it does | Repo |
|---|---|---|
| **Family Calendar** | Self-hosted family calendar synced to a Pimoroni Inky Frame e-ink display, with AI-assisted weekly meal planning. | [family_calendar](https://github.com/burakozg/family_calendar) |
| **inky-dashboard** | The Inky Frame 7.3" on the desk as a homelab dashboard: services, backups, AI credits, code drift and security on a page prepared each night, and Home Assistant, servers and backups checked live when a button is pressed. Lives in this repo; served by a second container from the `homelab-jobs` image. | [inky-dashboard](inky-dashboard/README.md) |
| **Podcast Digest Agent** | Monitors podcasts, decides which episodes matter, transcribes and summarises them into a weekly Markdown digest synced to Obsidian. | [podcast-digest](https://github.com/burakozg/podcast-digest) |
| **Security Digest** | Fetches security news, summarises and categorises it with an LLM, and delivers curated digests by email on a schedule. Runs as two independent instances from this one codebase — `security-digest` and `news-digest` — each with its own topics, schedule and Traefik route. | [security-digest](https://github.com/burakozg/security-digest) |
| **Tasting Log** | Photo/chat capture of whisky, coffee, and other tastings via Claude vision, with lookup and Obsidian sync. | [taster](https://github.com/burakozg/taster) |
| **Clippings → Topics** | Reads saved web clippings in the Obsidian vault, works out what each is about, and links them into the shared topic pages. | [clippings-topics](https://github.com/burakozg/clippings-topics) |
| **intake-digest** | A generic intake queue: takes a video or PDF link from a queue note (PDFs can also be uploaded on a login-gated page), gets the text, and writes a summarised Obsidian note. Formerly `video-digest`. | [intake-digest](https://github.com/burakozg/intake-digest) |
| **vault-ask** | Answers questions against the Obsidian vault (semantic retrieval plus the link graph), read-only — the web is only a labelled fallback. | [vault-ask](https://github.com/burakozg/vault-ask) |
| **shortlist** | A decision workspace for buying things: one persistent research conversation per decision, alongside a living comparison document it proposes edits to. | not yet published |
| **storyteller** | Interactive picture stories for a young child, steered by tapping answer buttons. | [storyteller](https://github.com/burakozg/storyteller) |
| **daily-tldr** | One daily TL;DR across the security and podcast digests (email, 07:30), and weekly long reads for an old Sony PRS-505 e-reader: the newest starred podcasts, video and PDF summaries as small books in collections, updated by a launch agent when the reader is plugged in. | [daily-tldr](https://github.com/burakozg/daily-tldr) |
| **homelab-auth** | One login for the homelab: replaces five apps' separate admin-panel keys with a single session, checked by Traefik's `forwardAuth` in front of each. See its own README for the DNS/cookie-domain mechanics. | [homelab-auth](https://github.com/burakozg/homelab-auth) |

(Links assume each repo is published under this name — update if you named
any of them differently.)

## Smart home and voice

| Piece | What it is | Docs |
|---|---|---|
| Home Assistant | The hub: devices, automations, the Assist voice pipeline. | [`homeassistant/`](homeassistant/README.md) |
| Zigbee2MQTT + Mosquitto | Zigbee devices over MQTT, through the SLZB network adapter; includes `z2m-watchdog`. | [`zigbee2mqtt/`](zigbee2mqtt/README.md), [runbook](zigbee2mqtt/RUNBOOK.md) |
| Matter server | Matter and Thread devices. | [`matter/`](matter/docker-compose.yml) |
| Music Assistant | Plays Spotify to the Pi, the Apple TV and the Cast speakers; voice "play X" through Home Assistant. | [`music-assistant/`](music-assistant/README.md) |
| Wyoming services | Speech to text, text to speech and wake word. | [`wyoming/`](wyoming/README.md) |
| Pi voice satellite | Microphone and speaker for Assist; also an AirPlay speaker. | [`pi-satellite/`](pi-satellite/README.md) |

## The platform

Everything runs on one x86 mini PC with Debian and plain Docker, as
`docker compose` projects deployed over ssh. [`server/`](server/README.md)
describes the machine and how to rebuild it.

Until 2026-11 these ran on a QNAP NAS under Container Station. The NAS now only
receives backups ([`m920q-backup/`](m920q-backup/README.md)). Two things
survived the move on purpose:

- **Names.** `NAS_SSH`, `nas_put`, `docker-compose.nas.yml` and the like now mean
  *the deploy server*.
- **Paths and addresses.** Project directories are still `/share/Container/<name>`,
  and containers kept their LAN addresses and Docker network names.

Habits worth keeping:

- Deploy scripts move files with `ssh host "cat > path" < local-file` (the NAS had
  no working `scp`; the scripts did not need changing).
  **Except for live SQLite databases** — see `nas_sqlite_get` below; copying
  one that way returns a plausible file that is silently missing data.
- Docker silently creates a **directory** at any bind-mount host path that
  doesn't exist yet. A deploy script that pushes config files before the
  container's first run avoids turning a typo'd path into a permanent,
  confusing empty directory.

## Networking: one shared macvlan, one static IP each

Every project that needs a stable LAN address (rather than a NAT'd port
mapping) joins the same macvlan network and claims its own
static IP on it — the standard way to give several unrelated Docker stacks
predictable addresses on one physical NIC without them colliding or needing
`ports:` entries. Two things about *this* NAS's macvlan are non-obvious
enough that they cost real debugging time across more than one project
(observed on the NAS; the first still holds on the server):

- **The host cannot reach its own macvlan children** — a property of how macvlan
  works. Bridge containers on the same host are affected too, so the server has a
  shim interface (`server/files/macvlan-shim.sh`). **A new container with a LAN
  address must be added to `CHILD_IPS` in `server/.deploy.env`**, followed by
  `server/setup.sh`.
- **No embedded Docker DNS on this network**, and container-to-container
  traffic between two macvlan addresses has been observed to fail outright
  even by IP. Anything that needs reliable service discovery between
  containers on the same host uses a private bridge network instead — the
  macvlan address is for the LAN's benefit, not for containers talking to
  each other.

  That is a real observation, but it is not universal, and it is worth
  knowing which since the alternative is assuming a working path is broken.
  Measured 2026-09-03: `podcast-agent` reaches `intake-digest` at its qnet
  address, macvlan-to-macvlan on this host, 12 connections out of 12, median
  0.5 ms — the first one costing ~113 ms while ARP resolves. So this pair
  works and the `video_digest` import (below) depends on it. Test the actual
  pair before designing around the warning; if one does fail, the fix is to
  put both containers on a shared bridge, not to give up on the integration.

- **A recreate can leave a pinned-MAC container completely unreachable for a
  while even though the MAC didn't change** — not the "Docker randomises the
  MAC" failure mode pinning already fixes (see below), a different one:
  `Up`/healthy, but nothing on the LAN gets so much as a TCP reset, right
  after a fresh interface comes up. Self-heals the moment the container sends
  any outbound packet — `docker exec <container> <anything that opens an
  outbound connection>` forces it immediately instead of waiting it out.
  Measured during the `homelab-auth` migration (2026-09), on both
  `family-calendar` and its own container-to-container pair.

### A second, private network for apps behind central login

Several apps (`shortlist`, `podcast-digest`, `vault-ask`, `security-digest`,
`news-digest`, `taster-admin`, `family-calendar`, plus the `governance` site,
the `llm-manager` registry and the `homelab-jobs` container) have moved off individual qnet addresses
onto `homelab-internal`, a single plain Docker bridge shared with Traefik via
`docker network connect` — created once, not owned by any one project's
compose file. See `homelab-auth/README.md` for why (in short: `Traefik →
forwardAuth → the app` needed one reliable network all three could share, and
a plain bridge has Docker's embedded DNS, which the macvlan above does not).
Apps on this network are reached by container name, not a static IP, and are
no longer directly reachable from the LAN at all except through Traefik —
that's deliberate, not a regression: it's what makes the login gate in front
of them actually mean something, rather than being one of several ways in.

`family-calendar` is the one exception, and stays on **both** networks
permanently: its physical Inky Frame e-ink display fetches by a fixed raw LAN
IP baked into on-device firmware, with no DNS and no remote-update path, so
that address can never go away. See that project's own docs for how its
admin panel is still kept off the direct-IP path despite that.

## Names, DNS and HTTPS

Every web app answers at `https://<app>.homelab.example.com` (your own domain,
one sub-zone; the real one is in each project's git-ignored `.deploy.env` as
`HOMELAB_DOMAIN`). Plain HTTP redirects to HTTPS, except for the status and
deploy probes, which send the host header plus `X-Homelab-Probe: 1` to Traefik
over HTTP and are let through.

| Piece | What it does |
| --- | --- |
| Traefik (`traefik/`) | Terminates TLS with one wildcard Let's Encrypt certificate for the sub-zone. It is requested through the DNS provider's API (DNS challenge), renewed automatically about 30 days before expiry, and stored in `acme.json`. A router named `homelab-tls-probe` is what triggers the first request. |
| dnsmasq (`homelab-auth/`) | Answers every name under the domain with Traefik's address. Nothing else. |
| The router | The **only** DNS server in DHCP. A forward-domain rule sends the homelab domain to dnsmasq; everything else is resolved as before. |
| `homelab-auth` | The shared login. Its cookie is scoped to the domain and set `Secure`, and its login page is on the HTTPS name. |

Why the router and not dnsmasq in DHCP: a server outage (or reboot) used to cut
internet access for every device. Now it only hides the homelab names, and they
recover within a second of dnsmasq starting. A public resolver as second DNS
server does not work either: devices use it at random and get no answer for the
homelab names.

Apps with their own host allow-list (Family Calendar's `ALLOWED_HOSTS`,
`ADMIN_HOST`) need the new name added, or they answer 421.

Adding an app: add a `*-tls` router to Traefik's `dynamic-config.yml` (host
`<app>.<domain>`, entry point `websecure`, `tls: {}`), keep its deploy probe on
the HTTP path above, and add the name to the app's own allow-list if it has one.
The router needs no change: the wildcard already covers the name. The router's
console and the NAS web interfaces (self-signed HTTPS backends) can be reached
through Traefik too, with certificate checking skipped for that one hop, but then
they see the server as the client for every login; use their own addresses if
that matters.

Certificate trouble: `docker logs traefik-1 | grep -i acme`. The DNS provider's
token must keep the "edit DNS" permission for this zone only.

## Keeping the server off the public internet

None of these services port-forward anything. Three different patterns
cover "reachable when I'm not home" without ever exposing the server directly:

1. **LAN-only, login-gated.** No public exposure at all — the service only
   answers on the home network, and admin actions require being logged in
   even there. Simplest option when remote access isn't a requirement
   (Security Digest, Podcast Digest Agent, shortlist, vault-ask). This used
   to mean a bearer token per app; as of the `homelab-auth` migration
   (2026-09) it means one shared login via Traefik's `forwardAuth` instead —
   see that project's README for the mechanics and for which apps still keep
   a direct per-app token (`taster`'s relay, deliberately, since its one key
   also drives routine phone use with no admin/non-admin split to gate
   separately).
2. **Outbound-only via a small cloud relay.** A tiny relay service (Fly.io)
   is the only internet-facing piece; the server-side worker polls it
   *outbound* for jobs and posts results back the same way, so nothing ever
   listens for inbound connections at home (Tasting Log).
3. **Real HTTPS on a private IP.** A reverse proxy on the server gets a genuine
   Let's Encrypt certificate via a DNS-01 challenge (proves domain
   ownership through a DNS TXT record, never an inbound connection), for a
   public DNS name that resolves to a private LAN address. Lets a
   cloud-hosted PWA embed the home app in an iframe — browsers require
   HTTPS for that — without opening a port (Family Calendar).

## Which model runs what: the LLM manager

Every app used to name its own models in its own `config.yaml`, so retiring one
(Gemini 2.5 Flash, December 2026) meant finding and redeploying every app that
used it. [`llm-manager/`](llm-manager/README.md) is the one place that maps
*kinds of work* to models.

- An app names a **task** (`security-digest/news` + `digest`). The manager maps
  it to a **profile**: a kind of work (`llm`, `vision`, `embedding`, `asr`, `tts`)
  at a complexity tier (`light`, `standard`, `heavy`) with an ordered model chain.
  11 profiles cover today's 19 tasks. The admin page is
  `https://governance.<domain>/llm`, behind the central login.
- It is a **registry, not a proxy**. It never sees a prompt; apps still call
  OpenRouter or Ollama themselves, so an outage stops nothing. Each app asks at
  start-up, caches the answer on disk, and falls back to the cache and then to
  its own `config.yaml` when the manager cannot be reached (taster asks every
  minute instead, so a change there applies without a restart).
- The registry outranks an app's own console overrides, and sits below
  environment variables. Speech-to-text model names are managed too (they must match
  what the speech server has loaded, so they live in one place). Left in each app's
  own config on purpose: text-to-speech and vault-ask's embedding model (changing it
  means re-indexing the vault). No Gemini model is a primary anywhere.
- Apps reach it as `http://llm-manager:8080` on `homelab-internal`; the
  `llm_client.py` each app carries is a vendored copy, watched by
  `llm-manager/vendor-check.sh`. The registry file
  (`/share/Container/llm-manager/data/state.json`) is in the nightly server
  archive.
- taster's worker is deliberately isolated from the shared network, so
  `taster-admin` refreshes the answers on disk for it.

The Models page on the governance site shows the live mapping and which tasks are
actually asking for it ("own config" = the app is not wired up or not deployed
yet).

## AI credits

`server/files/credits-check` (a systemd timer, installed by `server/setup.sh`)
reads the prepaid balances every 30 minutes: OpenRouter's account balance, which
any app's key can read, and ElevenLabs' characters left in the period, which
needs a key with the "User: Read" permission. The result is the status page's
"AI credits" table. It mails when OpenRouter is under $5 or ElevenLabs under 20%
(at once, daily while low, once when topped up), through the backup alert's mail
settings. A balance it cannot read shows as a warning on the page and is never
mailed. `sudo credits-check test` prints the balances and sends a test mail.

## Weekly security scan

[`security-scan/`](security-scan/) runs on the server as a systemd timer (Sunday
04:00, after the 02:30 backup). It scans the LAN subnets with nmap and compares the
open ports with last week's, and runs trivy over every running image and over the
app directories (vulnerable dependencies in lock files, secrets lying in files,
risky compose settings). Secret values never reach the report or the mail, only
the file and the rule that matched. The mail lists what is new since the last scan;
the full list is `/var/lib/security-scan/latest.json`. `security-scan check` fails
when the last scan is missing, failed or older than nine days. Install or update
with `security-scan/install.sh` (real subnets and mail settings in the git-ignored
`.deploy.env`). Its first catch was a critical `certifi` CVE in family_calendar.

## Deploying: one contract, every repo

Every project deploys with `./deploy` at its repo root. No `deploy.sh`, nothing
nested under `qnap/`, and — the point of the exercise — no per-repo flag to
remember. A bare `./deploy` does the whole correct thing for that project.

| verb | what it does |
|---|---|
| *(none)* | same as `up` |
| `ship` | build the artefact and put it on the server. **Never touches containers.** |
| `apply` | make the server run what was shipped (see `LIFECYCLE` below) |
| `up` | `ship` then `apply` |
| `render` | write `deploy-out/…` with real values filled in |
| `check` | health-probe and report |
| `help` | usage |

Projects keep extra verbs of their own where they earn one (`mac`, `data-pull`,
`sync-check`, `proxy`, `backup`, `relay`).

### Deploys refuse a dirty tree

`nas_ship_image` stops when the repo has uncommitted changes, because the image would be labelled `<sha>-dirty` and show as drift on the status page for ever. Commit, then deploy; `NAS_ALLOW_DIRTY=1 ./deploy` ships a test deploy anyway. After `apply` the library also asks the server to collect and queues a status refresh, so the page is current within about a minute.

### `LIFECYCLE`, declared per project

Every project is now **`LIFECYCLE=compose`**: `apply` ships the compose file and runs
`docker compose up -d` over ssh. Every deploy is one command, on every project.

The setting remains because it earned its keep during the migration. Two of the
four were `LIFECYCLE=station` — their containers belonged to Container Station
Applications, so `apply` rendered YAML to the clipboard and told you to press
Recreate, and deliberately never ran `docker run`/`stop`/`rm` itself. Declaring
that per project is what let a bare `./deploy` be correct everywhere while the two
models coexisted, instead of asking you to remember a flag. Both have since moved
to `compose`; `station` is kept documented for anything added later that genuinely
needs the UI to own its lifecycle.



### Pin MAC addresses on the macvlan

Anything with a LAN address must pin its MAC, per network (`networks.<net>.mac_address`,
not on the service — a service-level pin lands on only one interface and picks the
wrong one on a multi-network service). `nas_mac_for_ip` derives it, and each
project's `./deploy` fills it in at deploy time so the value — which encodes the
real LAN address — stays out of git.

Docker randomises the MAC on every `create` for macvlan, unlike bridge networks
where it derives one from the IP. The router then keeps answering for the old MAC,
and the container comes back healthy, correctly routed, able to reach the internet,
and **unreachable inbound for minutes** — with its healthcheck none the wiser,
because that probes localhost from inside. It self-heals once the container sends
anything outbound, which makes it maddening to diagnose. Pin the MAC and a recreate
is invisible instead.

This is what retired the old `--skip-run` / `--no-up` split. Those flags existed
because a script *could* do the wrong thing to a Container Station-managed
container — reverting it to port mappings and losing its static IP, silently.
Deleting that code path was worth more than documenting the flag. The one
remaining escape hatch, `--no-apply` (stop after `ship`), is spelled the same in
all four repos and is now rarely needed.

### Variable names

Set in each repo's git-ignored `.deploy.env` (see its `deploy.env.example`):

| var | meaning | default |
|---|---|---|
| `NAS_SSH` | ssh destination, `user@host` — **always** the deploy server account | `deploy@nas.local` |
| `NAS_SSH_PORT` | | `22` |
| `NAS_APP_DIR` | this project's directory on the server | per project |
| `NAS_DOCKER_BIN` | docker on the server | `/usr/bin/docker` |
| `NAS_PLATFORM` | cross-build target | `linux/amd64` |
| `APP_LAN_IP` | the **container's** address on the LAN macvlan (suffixed when a project has several: `APP_LAN_IP_NEWS`) | placeholder |

**`NAS_HOST` is retired and rejected with an error.** It used to mean the ssh
destination in two repos and a container's macvlan IP in a third, so a value
copied between repos either broke the deploy or aimed ssh at a container. Since
`.deploy.env` is git-ignored, nothing in any repo could migrate it automatically
— the error is what turns a forgotten rename into a loud failure.

### `deploy.lib.sh`

The ssh/transfer plumbing all four had grown separately — and disagreed on —
lives in `deploy.lib.sh` here, **vendored** as a byte-identical copy into each
project. Copied, not depended on: each repo keeps standing alone when published,
which is the property this directory's opening paragraph is about. The cost is
that a fix in one copy is invisible to the others, so `./vendor-check.sh` reports
drift and `./vendor-check.sh --sync` re-vendors from the canonical copy here.

It carries the best version of each piece rather than a fresh rewrite: the
key-auth probe that stops a non-interactive deploy hanging on a password prompt,
the byte-count check after every file push, the non-empty check on every pull
(its absence is what once let a deploy delete admin-panel edits it had failed to
fetch), the manifest prune that makes a source push a mirror rather than an
overlay, and the `docker image inspect` after every `docker load`, because
`docker load` exits 0 after failing mid-stream.

#### `nas_sqlite_get` — the one case `ssh cat` gets wrong

`nas_sqlite_get <container> <db-path-in-container> <local>`. Use it for any
SQLite database a running container is writing to; never `nas_get`.

Every database here runs in **WAL** mode, where committed transactions live in
a `-wal` sidecar until a checkpoint folds them into the `.db`. Copying the
`.db` alone therefore yields a file that opens fine and passes
`PRAGMA integrity_check` while missing recent writes — sometimes all of them.
Demonstrated on a database with three committed rows:

```
live db: .db=4096B  -wal=20632B  (3 rows committed)

naive  ssh cat .db    : integrity=ok   QUERY FAILED — no such table: notes
safe   nas_sqlite_get : integrity=ok   rows=3
```

Both report `integrity=ok`. Nothing warns you the copy is empty — and whether
it is depends on when the last checkpoint happened, so it fails intermittently
and looks like something else. `nas_get`'s non-empty check cannot catch this:
the file is 4 KB of valid header, not zero bytes.

The snapshot runs **inside the container** because it cannot run anywhere else:
the NAS this was written for had neither `sqlite3` nor `python` on the host. The application
images have python, and SQLite's online backup API takes a consistent snapshot
while the application keeps writing — no stop, no downtime. Verified against
vault-ask's live 62 MB index: integrity ok, full row counts, service
uninterrupted.

Note the redirect-inside-`sh -c` rule applies here as everywhere:
`docker exec <c> wc -c < /path` resolves the redirect in the *host* shell and
reports "No such file" for a file that is present in the container. That bug
was written, and caught, while implementing this function.

## Config that must never be tracked

Every project's deploy scripts and Docker Compose files read
per-deployment values (NAS host, static IPs, folder paths) as
`${VAR:-placeholder}`, sourced from a git-ignored `.deploy.env` next to a
tracked `deploy.env.example` template — so the real values exist in exactly
one place per project, are never in git history, and never need
re-exporting by hand. The same idea extends to app config that isn't
naturally an env var (recipient email addresses, branding strings): a
small git-ignored override file merged over the tracked defaults at load
time, rather than editing the tracked config directly.

## Writing into the vault

**Two vaults now, split 2026-09-02** — same CouchDB server (`taster-couchdb`),
two databases. `taster`'s content was never related to the other four's, and
splitting it out cleared the way for a second, non-security use of the same
sync mechanism (family-calendar's recipes and events). See "The vault split"
below for why and how; everything in this section applies to either vault, a
new writer just needs to know which database it's joining.

**Security vault** (db `the_brain`) — four applications write notes into it:
`podcast-digest`, `security-digest`, `clippings-topics` and `intake-digest` —
plus `vault-sync.sh` below and the person whose vault it is. They share one
file whenever a note has to be one node in the graph: a topic page for
"Anthropic" that several of them describe. Splitting it would put two
`anthropic.md` in the vault and draw a graph that quietly lies about how much
connects.

**Hobby vault** (db `hobby`) — `taster` (tasting notes, `Tastings/`) and
`family_calendar` (recipes, events, birthdays — `Recipes/`, `Calendar/`), both
whole-file only. Nothing shared between them, so neither needs an owner tag or
frontmatter prefix.

The rules are in `~/.claude/skills/obsidian-vault-writer`, and they are not
optional — a writer that assumes it is alone destroys someone else's work
silently, and the damage looks like Obsidian losing notes rather than a bug.
In short: each writer owns a region marked with an HTML comment
(`<!-- begin:podcast-digest -->`) and a frontmatter prefix (`podcasts_`), merges
against **the vault** rather than its own copy, and never touches an unprefixed
key like `tags`. `podcast_agent/notes.py` is the reference implementation; the
other writers carry byte-vendored copies differing only in owner and prefix.

Owner tags in use in the security vault, so a new writer does not collide:

| owner tag | frontmatter prefix | writes |
|---|---|---|
| `podcast-digest` | `podcasts_` | `11 podcasts/`, `99 topics/` |
| `security-digest` | `security_` | `99 topics/` and its own digests |
| `clippings` | `clip_` | `99 topics/` only |
| `video-digest` ¹ | `video_` | `13 video-summaries/`, `14 video-transcripts/` (whole-file), `99 topics/` |
| *(vault-sync.sh)* | `source:` | `30 projects/`, `31 security/`, `32 hobbies/`, `33 home automation/`, whole-file |

¹ The owner tag names the *video writer*, not the service: `intake-digest` (renamed from `video-digest`) still writes `<!-- begin:video-digest -->` regions. It is
the name of a region inside notes that already exist, so renaming it would orphan every one.

The hobby vault's two writers (`taster`, `family_calendar`) don't appear here —
whole-file ownership on disjoint folders needs no owner tag.

### One app reading another: podcast-digest ← intake-digest

The only service-to-service link between these projects, and the one place a
note deliberately does **not** get written twice. `intake-digest` summarises a
video and writes `13 video-summaries/<video>.md` itself. The vault is a fine
place to keep that and a poor place to work through it — nothing there records
what has been read — so `podcast-digest` mirrors the summaries in as read-only
episodes and lends them its console: read/unread, starring, search.

It pulls rather than being pushed, over `GET /videos` on intake-digest with its
admin key (podcast-digest's own CouchDB is bound to loopback on purpose, so
nothing outside the NAS host can write to it). Imported episodes carry
`origin: "imported"` and a terminal `IMPORTED` status, which keeps them out of
every pipeline stage, the weekly digest, the narration — **and out of both of
podcast-digest's vault writers**. That last one is the point: intake-digest has
already written the note, and a second copy from a different owner tag is
exactly the collision the rules above exist to prevent. Each summary is in the
vault once, written by one application.

Configured on the NAS in podcast-digest's `.env`
(`PODAGENT_VIDEO_DIGEST__ENABLED`, `__BASE_URL`, `PODAGENT_VIDEO_DIGEST_API_KEY`)
and forwarded by its `docker-compose.yml`. Both halves are needed: that compose
file passes an explicit allowlist rather than an `env_file:`, so a variable set
in `.env` but missing from the allowlist is silently inert — the app boots
normally with the feature switched off and nothing in any log says why. This is
how the integration first shipped disabled.

`clippings-topics` also runs the **duplicate reaper** for all of them. The vault
is replicated twice over — iCloud syncs the folder while LiveSync syncs the same
notes through CouchDB — so when a server-side writer *creates* a note, a client
can find the path already taken and Obsidian appends `" 2"`. 54 notes had picked
one up by 2026-08-26. No *writer* can prevent it (the copy is made client-side,
after the write has already succeeded), so it is cleaned up afterwards, and only
when the copy is **byte-for-byte** its base — `10 raw/` legitimately holds `" 1"`
and `" 2"` files from the Web Clipper. Run it alone with:

```sh
cd ../clippings-topics && python -m clippings_topics --reap-only --dry-run
```

It **is** preventable at the device level, though the fix lives outside any
app: the race needs two things materialising the same new file at once, so
with exactly one device running the LiveSync client against this vault there
is nothing left to race — iCloud just propagates what that device wrote out to
everywhere else.

**A "just uninstall it on N-1 devices" attempt at this failed in practice
(2026-08-30) and is worth recording so it isn't retried.** Obsidian plugins
are not an OS/app-level install — they're files under the vault's own
`.obsidian/plugins/` folder. If iCloud syncs the whole vault folder (it does,
by default), `.obsidian` syncs too, so uninstalling the plugin on one device
deletes those files from the *shared* folder every device sees — it
propagated the removal to every device, including the intended hub. There is
no supported way to have the plugin present on some devices and absent on
others while iCloud syncs `.obsidian` for all of them; plugin presence is
vault content, not device state.

This is also confirmed by the plugin's own documentation, which is more
direct than this doc used to give it credit for: **"Do not enable this
plug-in alongside another synchronisation solution (including iCloud and
Obsidian Sync)."** Combining them was never a supported configuration — the
duplicate-note race above and the whole-vault plugin deletion are both
predictable consequences of doing it anyway, not two unrelated bugs.

**Corrected plan: drop iCloud for this vault entirely; LiveSync is the only
sync mechanism, on every device.** This is what the plugin is actually built
for (it already covers phone + laptop for the other four apps, with no
iCloud involved there), and it removes the race at the root rather than
containing it — with exactly one live sync channel, nothing races. **Done as
of 2026-09-01** — the Mac and both phones/iPad reconnected via LiveSync
directly, each bootstrapped through a brand-new empty local vault rather than
trusting the setup wizard's fetch/merge logic against an already-populated
one (two open upstream issues, vrtmrz/obsidian-livesync #800 and #607, both
involve exactly that path silently losing or corrupting content). The reaper
stays on regardless, as defense-in-depth for the day this gets violated
again.

## The vault split

`taster`'s content (`Tastings/`) never related to the other four apps' —
confirmed by an exhaustive grep before splitting it out, zero cross-links
either direction — so on 2026-09-02 it moved to its own database (`hobby`)
on the same `taster-couchdb` server, which also became the home for
`family_calendar`'s new integration (recipes, meal plans, events, birthdays,
kept live-synced, not a one-off export). A second database on the existing
server was the low-friction move: no new macvlan IP/MAC to pin, no new
CORS/LiveSync `.ini` (that config is server-wide, so it already covers
`hobby` for free), and `backup-vault.sh` needed only a second scheduled
invocation, not a code change.

Migration: taster's existing `Tastings/` data was copied into `hobby`
(byte-verified, 68/68 notes identical), taster's live deployment was
repointed at it (`COUCHDB_DB=hobby`, a new least-privilege member account —
see "Config that must never be tracked" — rather than the admin account it
was using before), and only once that was verified did `Tastings/` get
soft-deleted out of `tastings` (renamed `the_brain` on 2026-09-04, once it no
longer held any tasting) — which is what actually made it disappear
from the security vault on all four devices. The old copy was never touched
until the new one was confirmed working end to end, same discipline as the
iCloud migration above.

`family_calendar`'s writer (`backend/vault_writer.py`) is a new,
from-scratch vault integration — the app had no prior Obsidian/CouchDB code
at all — vendoring the same chunk+entry LiveSync client every other repo
carries a copy of. It rebuilds `Recipes/<id>.md` and
`Calendar/Events.md`/`Calendar/Birthdays.md` whole on every cycle (same
"rebuilt whole, never appended to" convention `clippings-topics` uses),
triggered from the app's existing mutation points rather than a new storage
layer.

## Backing up the vault

LiveSync copies on any device — Mac, phone, iPad — are sync artefacts, not
backups (`taster/tasting-log-design.md` §7). The vault's CouchDB — now two
databases, `the_brain` (security vault, four apps) and `hobby` (taster +
family-calendar) on the same server, see "The vault split" above — is the
one thing here that actually needs a backup story, and until 2026-08-30 it
didn't have a real one — only an unverified suggestion to fold it into a
generic QNAP backup job. `backup-vault.sh` replaces that with a tested
mechanism, modelled on `podcast-digest/scripts/backup.sh`:

```sh
cd homelab && ./backup-vault.sh                 # the_brain -> $VAULT_BACKUP_DIR
cd homelab && VAULT_DB=hobby ./backup-vault.sh   # hobby -> the same dir
```

This runs in the `homelab-jobs` container ([`nas-jobs/`](nas-jobs/README.md))
on the server, not from the Mac, which would skip nights while asleep. Dumps use
`_all_docs?include_docs=true&attachments=true`, gzip, are verified by streaming
(`gzip -t`, the `total_rows` header and the closing `]}`) before being published,
and 14 are kept per database.

| db | job | time |
|---|---|---|
| `the_brain` | `backup-the_brain` | 03:30 |
| `hobby` | `backup-hobby` | 03:45 |

Dumps are written on the server (`JOBS_BACKUP_DIR` in `nas-jobs/.deploy.env`)
and sent to the NAS twice an hour by `vault-dump-push`
([`m920q-backup/`](m920q-backup/README.md)). `nas-jobs/deploy check` only sees
the server's copies; `sudo vault-dump-push check` on the server shows what the
NAS actually holds.

```sh
nas-jobs/deploy run backup-the_brain    # run one now
nas-jobs/deploy check                   # newest backup per database, and its age
```

A container that was down at 03:30 catches up when it starts rather than
waiting a day.

## Vault health checks

`vault-doctor.py` walks the whole vault daily (the `vault-doctor` job in
`homelab-jobs`, 04:00, 15 minutes after the last backup) looking for damage the four apps'
own bugs have produced — an empty note from a click on a dead `[[wikilink]]`,
or two frontmatter lines with the same key from LiveSync's line-level merge
duplicating one verbatim during a concurrent write (`podcast_agent/notes.py`
has carried defenses against the second one since before this tool existed).

```sh
./vault-doctor.py             fix what's mechanically safe, report the rest
./vault-doctor.py --check     the same scan, no writes
```

Two things it fixes outright — a zero-byte note outside `10 raw/` (nothing
but an app auto-creates one; `10 raw/` is the human's own Web Clipper saves,
so an empty note there might be an intentional placeholder and is reported
instead), and an exact duplicate frontmatter line. Everything else is
reported, never guessed at: two lines with the same key but *different*
values are a real disagreement between writers (see the obsidian-vault-writer
skill, "leave both, where a human can see them"), and two topic notes whose
basenames differ only by punctuation or case (`threat-locker.md` next to
`threatlocker.md`) may have already accumulated genuinely different content
under each. It pages through `_all_docs` 500 at a time (peak ~170 MB; the
old read-everything version peaked at 520 MB and would not fit on the NAS). Its
log is the container's: `nas-jobs/deploy logs`.

The same nightly job records its findings in `vault-health.json`, and the status
page surfaces anything found in the "worth attention" list. A stub or an
exact-duplicate frontmatter key shows as a `warn` that says it self-heals by the
next scheduled run; a value conflict or a near-duplicate topic pair shows as a
`warn` that names the note(s) and stays until a person resolves it —
vault-doctor never touches either. Findings older than 36 h are drawn as stale.

## Is everything fine?

The answer is a page on the server, `https://<governance host>/`, behind the same
login as the apps, plus `./status.sh` for the terminal. The work is split by
what each side can see:

- **Server, `homelab-jobs`** (every 30 min): health endpoints and queues, backup
  ages, vault counts. Anything that needs only the network. It renders the page.
- **Server, `homelab-status.timer`** (every 30 min, on the host, installed by
  `server/setup.sh`): container state and restart counts, how far each running
  image is behind the source, config drift, vault destination.
- **Mac** (`com.homelab.status-fast`, every 30 min; `status-slow`, daily 04:00):
  what exists only here — each repo's HEAD and unpushed work (`source.json`),
  test suites and outdated packages. The package count is read from the image the
  container actually runs on the server (a throwaway container lists what is
  installed, PyPI says what is newest), not from a venv on the Mac.
  "Commits behind" ignores newer commits that only touch docs, tests or
  `deploy.lib.sh`, which cannot change what the image runs.

```sh
./status.sh            # send the source state, pull the server's results, print
./status.sh --slow     # test suites and outdated packages (minutes)
./status.sh --print    # pull the server's results, print the summary
./status.sh --publish  # push the Architecture and Models pages
```

Three properties are deliberate, and each exists because of a specific way this
kind of tool goes wrong:

- **No collector gets more than it needs.** The jobs container has no
  `docker.sock`, which would be root-equivalent; container checks run as a host
  service instead. Revisions and drift are compared with what the Mac last sent,
  so after a commit they update when the Mac next runs.
- **Every section carries its own timestamp, and a stale one is drawn in red.**
  The failure mode of a dashboard is not being wrong, it is being old while
  looking current — turning "not checked since Tuesday" into a reassurance.
- **One unreachable app degrades its own row and the run still exits 0.** A
  collector that aborts on the first problem is useless on the day it is needed.

### Reaching apps behind Traefik

Apps on `homelab-internal` (see "A second, private network..." above) have no
LAN address for the collector to curl directly any more. `registry.py`'s
`App.traefik_host` names the `Host:` header for these — the request still goes
to Traefik's own qnet address, with the app's real hostname sent as the header
so Traefik's Host-based routing picks the right service. This only reaches
paths a Traefik router explicitly leaves unauthenticated (security-digest's and
news-digest's `/status`, vault-ask's non-admin routes, and — added 2026-09-29
specifically so this probe would keep working — podcast-digest's and
shortlist's `/healthz`); anything else just gets `forwardAuth`'s 302, which
reads as an error rather than a health result. That carve-out lives in the
NAS's own `dynamic-config.yml`, not in any repo — see "Keeping the NAS off the
public internet" above.

`App.codebase_of` marks a second running instance of another App's codebase
(`news-digest` → `security-digest`): the collector still checks its container,
health and vault destination independently, but skips it in the repo-level slow
checks (tests, packages, line counts) so one codebase isn't tested and counted
twice under two names.

### Knowing what is actually deployed

The image tags here are static (`podcast-agent:1.0.0`), so a tag says which
project an image belongs to and nothing about which source built it. Every build
is now stamped by `nas_build_labels` in `deploy.lib.sh` with
`org.opencontainers.image.revision`, and the collector compares that against the
repo's `HEAD` — so "is the NAS running my current code?" is answered rather than
inferred from timestamps. A tree with uncommitted changes is labelled
`<sha>-dirty` rather than being cleaned up or refused; shipping uncommitted work
is normal here, and quietly labelling it with the last commit's sha would be the
actual lie.

An app that has not been deployed since this landed reports `unknown — redeploy
to enable`, which is the honest answer and not a failure.

Config drift (`App.shipped_config`) is checked the same bind-mount-first way:
hash the file at `app_dir` on the NAS host and compare it to the repo's copy.
`vault-ask` bakes `config.yaml` into its image instead of bind-mounting it, so
that path never existed on the host and the check falls back to hashing the
copy inside the running container — the same fallback `App.expect_vault_db`'s
check already needed for the same app and the same reason. Skipping that
fallback reads as "not readable on the NAS," which looks like a NAS problem and
isn't one.

### Where the page lives: `governance/`

The NAS renders the **Status** page itself, from the jobs container's `live.json`
merged with the Mac's pushed snapshots (`homelab-jobs` writes `site/index.html`;
the governance nginx serves it from a read-only `live` mount). The Mac publishes
only **Architecture** (hand-maintained board, `governance/content/`) and
**Models** (the model ids read from each repo's `config.yaml` with what each is used
for and its parameter count, checked against a hardware table, so a newly
configured model that nobody assessed shows up as "not in table"; plus the LLM
manager's central mapping, copied from the server at publish time), after the daily slow run. All behind Traefik's
`homelabAuth-forward` — the same single login as the apps. See
[`governance/README.md`](governance/README.md) and
[`nas-jobs/README.md`](nas-jobs/README.md).

### What it cannot do

**The page is only as fresh as its sources, and says so.** Every age on it is
recomputed in the browser against the viewer's clock, and a red banner appears
when a section is older than its stale threshold — so "the collector stopped"
reads as stopped, not as healthy. `./status.sh --print` pulls the NAS's live
signals first, so it is the always-fresh terminal view. If the `homelab-jobs`
container itself dies, the page stops refreshing and goes red; `nas-jobs/deploy
check` is the direct test.


## The Obsidian vault

`vault-sync.sh` pushes these projects' main docs into the Obsidian vault, so the
copy you read on your phone is the current one rather than whatever was pasted
months ago. They are grouped into numbered folders (split out of `30 projects/` on
2026-12-13): `30 projects/` is the platform (`homelab`, `homelab-auth`, and the
hand-written IP index), `31 security/` the security-vault apps (daily digests,
podcast and video digests, clippings, vault-ask), `32 hobbies/` the hobby-vault
apps (taster, family calendar, shortlist, storyteller) and `33 home automation/` Home
Assistant, Zigbee2MQTT, Wyoming and the Pi satellite. The manifest in the script
says which note goes where.

**vault-ask does not index any of these folders.** Those notes hold real
addresses, so its `corpus.exclude` (`3[0-9] */**`) drops every 30 to 39 folder,
and `personal_paths` lists the four as a backstop. A later `34 ...` folder is
excluded automatically.

```sh
./vault-sync.sh --check    # what would change
./vault-sync.sh            # write it
./vault-sync.sh --adopt    # one-time: take over older hand-placed copies
```

Three things it is careful about:

- **It only writes files in its own manifest.** Hand-written notes beside them —
  the LAN address index, `daily-digests/Deploy` — are never touched. A managed
  note is identifiable by the `source:` line in its frontmatter, and the script
  refuses to overwrite a file that lacks one unless you pass `--adopt` (which
  backs the original up outside the vault first).
- **Unchanged docs produce byte-identical files**, so a run writes nothing when
  nothing changed. The vault replicates over both iCloud and Obsidian LiveSync;
  a timestamp in the header would mean re-replicating every note on every run.
- **Compose files come from `deploy-out/`, not the tracked template.** Those are
  rendered with the real addresses and MACs, which is what makes them useful as
  an ops reference. Prose docs keep their placeholders — substituting into prose
  would risk a doc that is subtly wrong rather than obviously generic — so each
  note instead gets the project's real values prepended from its `.deploy.env`.

The vault is a reference copy, never a source: edit the doc in its repo and rerun.

## License

MIT — see [LICENSE](LICENSE).
