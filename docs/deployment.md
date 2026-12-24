# Deploying Callsight

A production setup on one Linux host with Docker: TLS at an nginx proxy, nothing else exposed,
required secrets, backups. The legacy deployment was exercised before release (see "Checked").

**Native release draft: do not deploy or merge yet.** The canonical app image no
longer embeds FFmpeg. Review [native qualification](native-release-qualification.md)
and update the coordinated deployment controller before any migration. Existing
production keeps its current image and configuration until separately approved.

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
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --no-build
# API keys remain available for scripts and integrations.
```

What the production override changes:
- **nginx** terminates TLS (HTTP redirects to HTTPS) and sets HSTS, `nosniff`, `Referrer-Policy`
  and `frame-ancestors 'none'`. It caps request bodies at 510 MB and rate-limits each client
  to 20 requests/s (burst 60), returning 429 beyond that. Edit `deploy/nginx.conf` to tune these.
- **The API, Postgres and MinIO are not published on the host.** Only ports 80 and 443 are.
- **Every service restarts** unless stopped.
- The HTTP→HTTPS redirect assumes the standard port 443.

Native mono diarization is not yet supported. Keep existing configured legacy installations unchanged until a compatible solution is verified.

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
 # STOP: the two-role legacy updater must not deploy this native draft.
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

### Exact-image native release preflight (not deployment)

Build the canonical application and native sidecar from the same full revision,
then pass the local immutable image IDs, not mutable tags:

```sh
python3 scripts/native_release_preflight.py FULL_APPROVED_GIT_SHA APP_SHA256 NATIVE_SHA256
bash scripts/qualify-native-release.sh APP_SHA256 NATIVE_SHA256 PINNED_ASSETS english en
```

The old two-role preflight refuses to issue an override for the new topology.
The production Compose refuses to resolve without the explicit app and native
images, pinned model assets and model/language selection. Before any release,
coordinate all three roles, validate migrations, record prior immutable images
and exact original Compose configuration, and verify backup/restore. Native
spool and socket directories must be private and empty at startup. Crash cleanup and coordinated host resource/claim recovery qualification remain blocked; the Postgres heartbeat is implemented and tested. Do not delete a stale spool or
socket automatically; first stop and inspect the owning worker/service with
the operator. No destructive or automatic rollback is authorized by a passing
planner.

## Dependency maintenance

The canonical Python 3.12 app-only image and CI use hash-verified requirements files. The
application package is built offline with locked pip and setuptools versions, and
the default image uses digest-pinned Node and Ubuntu Noble bases with Ubuntu's signed Python 3.12 packages in an isolated virtual environment. Legacy ASR and optional diarization remain separate Python code paths, not
installed in the canonical app container. The native worker has a separate
locked source, vendor binary and package inventory.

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
fail) and native inference image (medium or higher findings fail). Scanner errors also fail. Grype is fetched from its official release and
checked against the pinned SHA-256 before execution; update its version and
checksum together after reviewing the official release. These checks do not
publish or deploy images. Dependabot is configured for reviewable weekly
dependency-update PRs; GitHub repository security settings are unchanged.
Do not bypass or auto-merge failed security checks. These gates detect known
advisories only, not every possible flaw.

The legacy worker used PyAV 19.1 and bundled FFmpeg 9.1; the replacement
application Dockerfile installs no PyAV or faster-whisper. The separate native
runtime uses the pinned Symphonia decoder, CTranslate2 and ONNX Runtime
libraries; it contains neither Python nor SQLite. Real audio, Postgres queue,
MinIO, report and ranged playback qualification is required on these images.

Ubuntu Noble was selected because Ubuntu reports patches for the critical
Perl CVE-2026-151128 and CVE-2026-151129 in 5.38.2-3.2ubuntu0.9. The image
installs signed package upgrades and refuses a present older perl-base;
the ARM64 candidate probe checks Python, glibc, appuser ownership, workdir,
home and dependency integrity. The old UID/GID (1000) and mounted model
cache path are preserved. Candidate-only checks do not invalidate historical
rollback images; health, image identity and migration parity still apply.
Any findings above the unchanged respective gates continue to fail CI. This is
a candidate, not a claim of complete security or production readiness.
