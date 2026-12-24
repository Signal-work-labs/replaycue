# ReplayCue

Self-hostable, open-source conversation intelligence for sales and customer calls.
Feed it a call, get back a summary and flagged risks (pricing objections, competitor
mentions, no next step, rep talking too much), with every insight linked to the exact
transcript lines that support it.

> **Status: v0.8.0, early.** Text and audio calls, rule-based and local-LLM analysis, a web
> UI, a webhook connector, API keys with per-organization separation, single sign-on with admin
> roles, and an audit log all work and are tested. Speaker separation for mono recordings and
> search by meaning are opt-in (see below). Zoom, Google Meet and HubSpot connectors are built but untested against the live services. It has only
> been measured on synthetic calls so far. Run it behind a reverse proxy for TLS and rate
> limiting. See the [roadmap](docs/roadmap.md).

![ReplayCue review workspace: a fictional pricing objection linked to the buyer’s words at 07:42](docs/images/replaycue-call.png)

## Why

Conversation-intelligence tools are sold per seat and keep your recordings on someone
else's servers. The software around the models is the replaceable part. ReplayCue aims
to be a self-hosted alternative where you choose the models and keep the data. Today that means
local models through Ollama; nothing leaves your servers.

*Pricing and existing open-source projects have been surveyed; whether buyers want this has
not been validated with users yet.*

## What works today

| Capability | State |
|---|---|
| Parse text transcripts (`[mm:ss] Speaker: text`) | Working, tested |
| Rule-based analyzers: talk ratio, pricing/timing objections, competitor mentions, next step, action items | Working, tested |
| Evidence links (segment id, timestamp, speaker, quote) on every insight | Working, tested |
| Optional LLM summary via local Ollama | Run against a live Ollama (llama3.1 8B and llama3.2:3b) during the evals; the summary text itself is not scored |
| CLI and HTTP API (`/health`, `POST /v1/analyze`, `GET /v1/calls`, `GET /v1/calls/{id}`) | Working, tested |
| Postgres persistence (calls, segments, insights with evidence) when `CALLSIGHT_DATABASE_URL` is set | Working, tested against Postgres 16 (`CALLSIGHT_TEST_DATABASE_URL=... pytest`) |
| Audio: `POST /v1/calls/upload` → MinIO → background worker (faster-whisper, speakers split by stereo channel) → stored report | Working, tested: full stack verified with a real 2-min stereo call (about 50 s to transcribe on CPU in Docker) |
| `docker-compose.yml` (Postgres+pgvector, MinIO, API, worker, optional Ollama) | `db`, `minio`, `api` and `worker` built and run. MinIO is Chainguard's build (`minio/minio` is no longer published), pinned by digest |
| Web UI at `/`: upload, paste, call list, transcript with click-to-jump evidence and audio seek | Working; checked in headless Chrome against real calls |
| Webhook connector (`POST /v1/orgs/{org}/connectors/generic/webhook`, HMAC-signed per org; transcript or https recording URL) | Working, tested (SSRF guard, signatures, worker fetch) |
| API keys, organizations (each key sees only its org's calls), audit log (`GET /v1/audit`) | Working, tested including cross-org access attempts |
| LLM analyzer `llm_insights` (objection types incl. authority/need, commitments, next step, sentiment shifts) with an eval harness | Working; see [evals/README.md](evals/README.md) for measured precision/recall |
| Single sign-on (any OIDC provider), allowed email domains, admin roles (manage keys, domains and admins in the UI) | Working, tested; sign-in checked end to end in a browser against Dex, a real OIDC server |
| Trends dashboard, bulk re-analysis, CSV export, printable summary, rule-based recap | Working, tested |
| Rep stats and call score (talk share, longest monologue, questions, back-and-forth, next step; 0–100 rubric) on each call, per-rep averages on Trends | Working, tested; rubric targets come from common coaching guidance and have not been checked against deal outcomes |
| Follow-up email draft per call (by the LLM when configured, else from the insights) | Working, tested; the LLM draft is not evaluated |
| Trackers: named phrase lists matched on every call, past ones included; hits on the call page and counts on Trends | Working, tested |
| Coaching comments on transcript lines; clip links that play just a range of lines (inside your organization) | Working, tested |
| Deals: link calls to deals, warnings (no call in 14 days, no next step, pricing or competitor on the last call) | Working, tested |
| Mono-recording speaker separation (pyannote, opt-in) | Working; checked on synthetic calls only, in the venv and in the Docker image (see below) |
| Semantic search across calls ("Meaning" on the Calls page, `GET /v1/search`, opt-in) | Working, tested; checked with `mxbai-embed-large` on the 30 eval calls (see below) |
| Zoom connector (signed recording webhook; imports Zoom's transcript, else the audio) | Tested against documented payload shapes only, not live Zoom. Setup: [docs/connectors.md](docs/connectors.md) |
| Google Meet connector (each person connects Google; the worker imports Meet transcripts every few minutes) | Tested against documented API shapes only, not live Google. Needs a Workspace plan with Meet transcripts |
| HubSpot (import deals; log each linked call's summary as a note on the deal) | Tested against documented API shapes only, not live HubSpot. Setup: [docs/connectors.md](docs/connectors.md). Salesforce not started |
| Telephony connectors (dialers) | Not started |

## Try it (no dependencies beyond Python 3.10+)

```bash
cd services/api
PYTHONPATH=src python -m callsight analyze ../../examples/sample_call.txt --competitor AcmeCall
PYTHONPATH=src python -m callsight analyze ../../examples/sample_call.txt --json
```

Run the tests:

```bash
cd services/api
pip install -e ".[dev]"
python -m pytest              # unit tests; Postgres/MinIO tests are skipped

# Full suite, as CI runs it (needs Docker):
../../scripts/test-services.sh up && eval "$(../../scripts/test-services.sh env)"
python -m pytest
../../scripts/test-services.sh down
```

## Native candidate quick start (draft)

First build both ARM64 images and provision the pinned offline model as described in
[Native release qualification](docs/native-release-qualification.md). The Docker
stack now requires the native service; do not apply it to a live deployment.

```bash
docker compose up --build -d
docker compose exec api python -m callsight.admin demo
```

The second command loads six example calls into a `demo` organization and prints an API key.
Open http://localhost:8000, paste the key, and click any insight's quote to jump to the line.

## Run the stack

For a production deployment (TLS, backups, upgrades) see [docs/deployment.md](docs/deployment.md).

```bash
cp .env.example .env          # then change the passwords and set CALLSIGHT_SECRET_KEY
docker compose up --build     # API on http://localhost:8000
docker compose --profile local-llm up   # also start Ollama (set CALLSIGHT_LLM_PROVIDER=ollama)

# Create a workspace key (expires in 30 days; the secret is printed once):
docker compose exec api python -m callsight.admin create-key --org acme --name alice

# Example: an import-only integration key, expiring in 90 days:
docker compose exec api python -m callsight.admin create-key --org acme --name nightly-import \
  --purpose import --expires-in-days 90
```

Open http://localhost:8000, enter the key, then upload recordings, paste transcripts and browse
calls. Clicking an insight's quote jumps to that line and plays the recording from there.

```bash
curl -s localhost:8000/v1/analyze -H "Authorization: Bearer $KEY" -H 'content-type: application/json' \
  -d '{"call_id":"demo","transcript":"[00:00] Alex: Hi\n[00:10] Priya: The price is too expensive."}'
```

### Access control

- **Invite-only Google sign-in.** Configure the Google OAuth client with
  `<CALLSIGHT_PUBLIC_URL>/auth/callback` as a redirect URI and set
  `CALLSIGHT_GOOGLE_CLIENT_ID`, `CALLSIGHT_GOOGLE_CLIENT_SECRET`, `CALLSIGHT_PUBLIC_URL` and
  `CALLSIGHT_SECRET_KEY`. Users must accept an invitation sent to their Google account address;
  uninvited accounts are refused. Set `CALLSIGHT_SUPER_ADMIN_EMAILS` for platform administrators.
  A successful Google sign-in creates a server-revocable browser session in an HttpOnly,
  SameSite=Lax cookie that lasts 2 days (Secure when `CALLSIGHT_PUBLIC_URL` is https, which it
  must be in production). Google is used when signing in; normal app requests use the session cookie.
  API keys keep working for scripts and integrations.
- **Workspace invitations.** Platform administrators create workspaces and invite members or
  workspace admins from *Platform administration*. Resend/SMTP delivers the invitation link, which
  expires after 7 days and works once. The invitee accepts it, then signs in with Google using the
  invited address. Email is used only for invitations, not recurring sign-in links. See
  [deployment](docs/deployment.md) for the required environment variables.
- **Organizations and keys.** Every API key belongs to one organization. Keys are stored as
  SHA-256 hashes, shown once, and can be revoked from *Settings → Access* or with
  `python -m callsight.admin revoke-key --org acme --name alice`. Choose a purpose in Settings
  or use `--purpose workspace|import|read|export` on the CLI. New keys expire after 30 days by
  default; set `--expires-in-days` from 1 to 365. Existing keys keep working until revoked.
  Import keys can submit calls, read keys can browse calls, export keys can download CSV, and
  workspace keys provide full API access. Browser users sign in with Google. Workspace
  admins can be assigned to an API key or invited by email with the admin role.
- **Admins.** Admins manage access from *Settings → Access*: create and revoke API keys, remove
  invited members, and make other signed-in people admins. Everyone else sees it read-only.
  Create the first admin through a platform invitation, with an admin key
  (`create-key --org acme --name alice --admin`) or an SSO email
  (`grant-admin --org acme --email alice@acme.com`). Members can review and manage
  calls. Deleting calls, bulk re-analysis, CSV export, and audit-log access require an admin or
  a purpose-scoped export key for CSV.
- **Audit log.** Creating or reading a call, playing its recording, and every access change
  are recorded with who did it: `GET /v1/audit` (or *Audit log* in the UI).
- **Recordings** are played through browser sessions or 15-minute signed links because audio
  players cannot send an API key. Signed links are tied to the issuing key and stop working when
  it expires or is revoked. Set `CALLSIGHT_SECRET_KEY` so links survive restarts and work across
  API replicas.
- **Settings per organization.** Competitor names to flag are kept per org on the *Settings*
  page (`GET`/`PUT /v1/settings`); `CALLSIGHT_COMPETITORS` adds names for every org.
- **Speakers and re-analysis.** On a call page, rename speakers ("Speaker 1" -> "Alex") and mark
  the rep; saving re-analyzes the call (`PUT /v1/calls/{id}/speakers`). *Re-run analysis*
  (`POST /v1/calls/{id}/reanalyze`) applies the current competitor list, rules and LLM to an
  older call.
- **Trends.** The *Trends* page (`GET /v1/trends?days=30`) shows patterns across finished calls:
  how many raised each issue, competitors mentioned, calls per week, the share ending without a
  next step, and the calls that need attention most.
- **Export and bulk re-analysis.** *Export CSV* on the call list (`GET /v1/export/calls.csv`, same
  search/status filters, plus `days`) gives one row per insight with its evidence; cells that
  would run as spreadsheet formulas are defused. *Re-analyze all calls* on the Settings page
  (`POST /v1/reanalysis`, progress via `GET`) applies current settings to every finished call in
  the background. *Print* on a call page gives a clean one-page summary.
- **Deleting data.** `DELETE /v1/calls/{id}` (or *Delete call* in the UI) removes the call, its
  transcript, insights and recording from storage. `CALLSIGHT_RETENTION_DAYS=90` makes the worker
  delete calls older than 90 days, checked hourly. The audit log keeps a record that a deletion
  happened, but not the deleted content.
- Without a database, `POST /v1/analyze` is a stateless open endpoint (nothing is stored).
- **Request limits.** Uploads may be up to 500 MB and other requests up to 10 MB, enforced while
  the body streams in. Uploads are authenticated before any of the body is read. Rate limiting
  is left to the reverse proxy, because behind a proxy every client shares one address.

### Mono recordings: separating speakers (legacy provider only)

The native Docker candidate does not yet support mono diarization. The historical
Pyannote instructions below apply only to an independently installed legacy provider,
not to the canonical Dockerfile. Do not deploy the native candidate over a configured
diarization installation.

Stereo phone recordings already get one speaker per channel. Mono recordings (Zoom, Meet,
Teams exports) are one speaker unless diarization is on. With it, [pyannote](https://github.com/pyannote/pyannote-audio)
finds who spoke when and each transcribed word is given to the speaker talking at that moment.

1. Accept the model's terms (free account) at https://huggingface.co/pyannote/speaker-diarization-community-1
   and create a read-only token.
2. For a legacy local Python installation, install the optional diarization extra in an isolated environment.
3. Set `CALLSIGHT_DIARIZATION=pyannote` and `HF_TOKEN=<token>`, then start the worker.

Speakers come out as "Speaker 1", "Speaker 2", ... in order of first speaking; rename them
and mark the rep on the call page.

Diarization runs on top of transcription. On a 10-core Apple M4 CPU it took 0.6–0.7× the call's
length, against about 0.15× for Whisper `small`. In Docker with 4 CPUs, a 90-second clip took 69 s
to transcribe and diarize. On two-party test calls made with synthetic voices,
99.7–99.9% of words went to the right speaker, including with phone-band audio and background
noise. Two similar-sounding voices were merged into a single speaker, which leaves the call as it
would be without diarization. These calls have no crosstalk, so try it on a few of your own
recordings before relying on it.

### Searching calls by meaning (opt-in)

The Calls page searches call names and exact words. With semantic search on, a **Meaning**
switch next to the search box finds lines that say the same thing in other words: "they need
their boss to approve it" finds "my director would have to approve any new tool" and "I'd need to
run this by my VP". Each result opens the call at that line.

1. Start Ollama (`docker compose --profile local-llm up`) and pull an embedding model:
   `docker compose exec ollama ollama pull mxbai-embed-large`
2. Set `CALLSIGHT_EMBED_MODEL=mxbai-embed-large` for the API and worker.

The worker indexes every finished call, existing ones included, whenever it has no recording to
transcribe; the page says how many calls are still waiting. On CPU in Docker it indexed about 7
lines a second, so a large backlog takes a while the first time. Changing the model re-indexes
everything. Search itself took 60–340 ms per query.

On the 30 labelled eval calls, plain-English queries found the right lines well for pricing,
approval and "we don't need this", less well for timing, and poorly for competitor names; use the
word search for names. `mxbai-embed-large` did better there than `nomic-embed-text` (40% against
27% of the top 5 results being labelled lines). Results are ranked by closeness and always fill
the list, so the last ones can be off topic.

### Sending calls from another system (webhook)

Each organization has its own webhook secret and URL:
`python -m callsight.admin webhook-secret --org acme` prints both. POST JSON signed with
HMAC-SHA256 of the raw body:

```bash
BODY='{"call_id":"crm-123","recording_url":"https://files.example.com/calls/123.mp3"}'
SIG=$(printf %s "$BODY" | openssl dgst -sha256 -hmac "$WEBHOOK_SECRET" | sed 's/^.* //')
curl -s "localhost:8000/v1/orgs/$ORG_ID/connectors/generic/webhook" -H "X-Callsight-Signature: sha256=$SIG" -d "$BODY"
```

Send `transcript` instead of `recording_url` to analyze text right away. Recording URLs must
be https and must resolve to public addresses; the worker downloads them into storage.
Zoom and Google Meet have their own connectors: see [docs/connectors.md](docs/connectors.md).
New connectors implement `parse(body, headers)` and register under kind `connector`
(see `callsight/connectors.py`).

## How it is organised

```
services/api/src/callsight/
  models.py        Transcript, Segment, Insight, Evidence, CallReport
  interfaces.py    ASR / LLM / Analyzer protocols (the plugin contracts)
  registry.py      register("analyzer", "name") plugin registry
  providers/       text transcript parser, Whisper (audio), Ollama LLM
  analyzers/       rule-based baseline analyzers, LLM analyzer (llm_insights)
  pipeline.py      transcript -> analyzers -> optional LLM summary -> report
  service.py       entry point shared by CLI, API and worker
  store.py         Postgres persistence, job queue, audit log (all queries scoped by org)
  migrations/      numbered SQL migrations, applied at startup
  auth.py          API keys, orgs, signed recording links
  connectors.py    inbound webhook connectors
  worker.py        background transcription/analysis of recordings
  evals.py         precision/recall harness (python -m callsight eval)
  static/          built React web UI bundle (served at / and /assets)
  routers/         modular FastAPI route groups (calls, deals, analytics, settings, connectors, health)
  cli.py, api.py, admin.py, deps.py, schemas.py   CLI & HTTP API entry points
services/web/      React + TypeScript + Vite frontend (dev server proxies /v1, /auth, /health to :8000)
```

See [docs/architecture.md](docs/architecture.md) for the diagram and design decisions.

## Writing an analyzer

```python
from callsight.models import Insight, Transcript
from callsight.registry import register

@register("analyzer", "my_check")
class MyCheck:
    name = "my_check"

    def __init__(self, **_): ...

    def analyze(self, transcript: Transcript) -> list[Insight]:
        ...
```

Turn it on with `CALLSIGHT_ANALYZERS=talk_ratio,objections,competitors,next_step,action_items,my_check`,
or add it to `DEFAULT_ANALYZERS` in `pipeline.py`.

## Known limitations

- The baseline analyzers are keyword heuristics and still make mistakes. They were tuned on
  the same 30 labelled calls the eval harness measures, so treat
  [those numbers](evals/README.md) as a regression check, not real-world accuracy.
- Speaker roles are guessed (first speaker, or `CALLSIGHT_REP_NAMES`) unless set at upload
  or on the call page.
- Duration is approximate (start of the last segment).
- Only English-style keyword patterns are included.

## License

[Apache License 2.0](LICENSE). Third-party models you download (Whisper weights, Ollama
models) keep their own licenses.
