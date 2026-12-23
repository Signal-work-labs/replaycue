# Deploying Callsight

A production setup on one Linux host with Docker: TLS at an nginx proxy, nothing else exposed,
required secrets, backups. Everything here was run end to end before release (see "Checked").

## 1. Prepare

```bash
git clone https://github.com/de-ansh/replaycue && cd replaycue
cp .env.example .env
```

Set in `.env` (Compose refuses to start the production stack until these are set):

| Variable | Value |
|---|---|
| `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` | long random values (`openssl rand -hex 24`) |
| `CALLSIGHT_SECRET_KEY` | `openssl rand -hex 32`. Signs sessions and recording links; keep it stable |
| `CALLSIGHT_PUBLIC_URL` | the https URL people use, e.g. `https://calls.example.com` |
| `CALLSIGHT_SUPER_ADMIN_EMAILS` | comma-separated email allowlist for platform administrators |
| `CALLSIGHT_GOOGLE_CLIENT_ID`, `CALLSIGHT_GOOGLE_CLIENT_SECRET` | Google OAuth app for user and admin sign-in; add `/auth/callback` as an authorized redirect URI |
| `CALLSIGHT_SMTP_FROM` | Sender address on a verified domain in Resend |
| `CALLSIGHT_RESEND_API_KEY` | Resend API key for invitation delivery over HTTPS (recommended) |
| `CALLSIGHT_SMTP_PORT`, `CALLSIGHT_SMTP_USERNAME`, `CALLSIGHT_SMTP_PASSWORD`, `CALLSIGHT_SMTP_STARTTLS` | optional SMTP connection settings |
| `CALLSIGHT_SMTP_HOST` | Optional SMTP fallback if not using the Resend API |
| Optional: `CALLSIGHT_RETENTION_DAYS` | delete calls older than N days |

TLS certificates go in `deploy/certs/` as `fullchain.pem` and `privkey.pem` (or point
`CALLSIGHT_TLS_DIR` elsewhere), for example from Let's Encrypt via certbot on the host.

## 2. Start

Set the Google OAuth credentials, `CALLSIGHT_SUPER_ADMIN_EMAILS`, `CALLSIGHT_RESEND_API_KEY` and
`CALLSIGHT_SMTP_FROM` before starting the stack. Sign in with an allowlisted Google account and use
*Platform administration* to create
workspaces and invite their first members. Invitees accept their email link, then sign in through
Google with the same address. Email is only used for invitation delivery.

For Resend, set `CALLSIGHT_RESEND_API_KEY` to your API key and `CALLSIGHT_SMTP_FROM` to a sender
address on a verified domain. Invitations use Resend's HTTPS API, avoiding SMTP egress requirements.
SMTP remains available as a fallback when no Resend API key is configured. See
[Resend's send email API](https://resend.com/docs/api-reference/emails/send-email).

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
# API keys remain available for scripts and integrations.
```

What the production override changes:
- **nginx** terminates TLS (HTTP redirects to HTTPS) and sets HSTS, `nosniff`, `Referrer-Policy`
  and `frame-ancestors 'none'`. It caps request bodies at 510 MB and rate-limits each client
  to 20 requests/s (burst 60), returning 429 beyond that. Edit `deploy/nginx.conf` to tune these.
- **The API, Postgres and MinIO are not published on the host.** Only ports 80 and 443 are.
- **Every service restarts** unless stopped.
- The HTTP→HTTPS redirect assumes the standard port 443.

To separate speakers in mono recordings, build with `--build-arg EXTRAS=asr,diarize` and set
`CALLSIGHT_DIARIZATION=pyannote` and `HF_TOKEN` (see the README).

## 3. Back up and restore

```bash
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml" scripts/backup.sh
# -> backups/<timestamp>/database.dump + recordings/
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml" scripts/restore.sh backups/<timestamp>
```

- **Backup** takes a `pg_dump` of the database and copies every recording (object by object, not
  MinIO's internal files). Schedule it with cron and copy `backups/` off the host.
- **Restore** *replaces* the current database and puts the recordings back.
- A backup taken while calls are being processed may miss in-flight work. Run it at a quiet
  time, or stop the worker first.

## 4. Upgrade

```bash
git pull && docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Database migrations apply automatically when the API and worker start. Take a backup first.

## Checked

Before this guide shipped, all of the following was run on a local Docker host, using a separate
Compose project and a self-signed certificate:
- **Proxy:** the HTTP redirect, the API over TLS, and all four security headers.
- **Exposure:** the API, Postgres and MinIO had no published ports.
- **Limits:** a 601 MB request got 413 from nginx; a burst of 150 requests got 73 through and 77
  refused with 429.
- **Secrets:** Compose refused to start without `POSTGRES_PASSWORD`.
- **Backup and restore:** backup, then delete a call (its recording removed from storage), then
  restore. The call came back with a byte-identical 720 KB recording, and no temporary files were
  left behind.

### Exact-image release preflight (API and worker)

Use the same Docker daemon and platform as the intended rollout, and keep the current
Compose project name, files and environment. These commands are **preflight and planning**;
none starts/recreates production workloads:

```sh
python3 scripts/release_preflight.py preflight FULL_APPROVED_GIT_SHA
```

The clean build context is an archive of that commit, not the mounted working tree or
its local environment files. It labels the image, records its exact ID and migration
file hashes, and proves non-root API startup, rendered frontend assets, signed-out calls
denial, worker imports and writable worker cache in network-disabled containers. It does
not download an ASR model, check credentials, mutate the database or verify live connector
operations. Release images are exact artifacts, but independent rebuilds need not be
byte-identical because upstream dependencies and base tags can change.

Supply the reported IDs back to the preflight with `--api sha256:… --worker sha256:… --override`
to write a JSON Compose override (Compose accepts JSON). Before any service switch, record
the **running** API and worker containers' `.Image` values using `docker inspect`, not their
mutable tags, and retain both images from pruning. Back up Postgres and object storage and
verify a restore is possible. Record the actual database migration versions as a JSON
array using a short-lived read-only transaction on the existing DB, for example the SQL
`SELECT COALESCE(json_agg(version ORDER BY version), '[]'::json) FROM schema_migrations;`.
Do not copy DB credentials into command output or artifact files.

On a failed rollout, get that version list **again**, after the candidate is stopped
and before rollback, from the same production database. Run:

```sh
python3 scripts/release_preflight.py rollback \
  --previous-api sha256:… --previous-worker sha256:… \
  --candidate-api sha256:… --candidate-worker sha256:… \
  --applied current-schema.json > rollback.compose.json
```

If and only if that succeeds and an operator confirms there were no non-migration
data-format incompatibilities, append the generated override to the **same** deployment
Compose files and run `up -d --no-build --no-deps api worker` under the same project,
with no `down`, volume deletion, or other services recreated. Verify both new
containers' `.Image` values against the recorded IDs and recheck public health and
signed-out access. A failed planner invalidates the output; never use an empty or old
override. Any changed, new, missing or unknown migration blocks this path (even
apparently additive SQL); recover by a reviewed forward fix or a tested restore.
Exact rollback of the proxy, database, object store or other services is outside
this API/worker planner. Use that stack's separate change and recovery procedure.

## Dependency maintenance

The default Python 3.12 ASR image and CI use hash-verified requirements files. The
application package is built offline with locked pip and setuptools versions, and
the default image uses digest-pinned Node and Ubuntu Noble bases with Ubuntu's signed Python 3.12 packages in an isolated virtual environment. Optional custom
Docker extras (including diarization with its separate PyTorch CPU index) still
use their existing installer and are **not** covered by the default ASR lock or
candidate image scan. Do not treat those custom builds as verified by this CI.

To regenerate the locks, review changes to all four files and run the same CI
before merging. From the repository root:

```sh
cd services/api
uv pip compile --no-header --universal --python-version 3.12 --extra asr --generate-hashes pyproject.toml -o requirements-asr.txt
uv pip compile --no-header --universal --python-version 3.12 --extra dev --generate-hashes pyproject.toml -o requirements-dev.txt
printf 'setuptools>=77\npip==26.3.1\n' | uv pip compile --no-header --universal --python-version 3.12 --generate-hashes - -o requirements-build.txt
printf 'pip-audit==2.10.1\n' | uv pip compile --no-header --universal --python-version 3.12 --generate-hashes - -o requirements-audit.txt
```

PR CI and a weekly default-branch run audit pinned Python dependencies (any
reported vulnerability fails), npm dependencies (moderate or higher fails), and
the exact locally built ARM64 API/worker image (high/critical vulnerabilities
fail). Scanner errors also fail. Grype is fetched from its official release and
checked against the pinned SHA-256 before execution; update its version and
checksum together after reviewing the official release. These checks do not
publish or deploy images. Dependabot is configured for reviewable weekly
dependency-update PRs; GitHub repository security settings are unchanged.
Do not bypass or auto-merge failed security checks. These gates detect known
advisories only, not every possible flaw.

The worker uses PyAV 19.1 (official wheels bundle FFmpeg 9.1) to address
FFmpeg 8.1.3 findings including CVE-2026-135736. Faster-whisper 1.2.1
has not released its PyAV 19 compatibility fix, so the worker decodes
directly to 16 kHz arrays and passes those to Whisper. The candidate
smoke test verifies mono and stereo waveform decoding and verifies that
the transcription entrypoint passes numerical arrays, without downloading
a model. Optional ASR now requires Python 3.12+; text-only Python 3.10
support is unchanged. This removes the identified older FFmpeg wheel
but does not imply that every FFmpeg or Debian advisory is resolved.
Any remaining high/critical findings still block candidate CI.


Ubuntu Noble was selected because Ubuntu reports patches for the critical
Perl CVE-2026-151128 and CVE-2026-151129 in 5.38.2-3.2ubuntu0.9. The image
installs signed package upgrades and refuses a present older perl-base;
the ARM64 candidate probe checks Python, glibc, appuser ownership, workdir,
home and dependency integrity. The old UID/GID (1000) and mounted model
cache path are preserved. Candidate-only checks do not invalidate historical
rollback images; health, image identity and migration parity still apply.
Remaining advisories (including unresolved FFmpeg findings) continue to fail
the security scanner. This is a candidate, not a claim of a clean scan.
