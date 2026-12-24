# Native transcription release qualification (draft, not deployable)

This branch consolidates the FFmpeg-free work into one candidate directly
against main. The candidate now replaces the canonical app Dockerfile and Compose
worker with the native long-protocol service; required CI builds and scans this
actual topology. This is still a draft and must not be merged or deployed before
compatibility and coordinated rollout qualification.
No production server, credentials, recordings, accounts or data are used.

## Proposed architecture

One API/worker application image, without the Python media/model stack,
and an ARM64 native sidecar linked to the pinned upstream CTranslate2 and
ONNX Runtime libraries, with a locked Symphonia decoder. The sidecar
has no network, runs non-root, with a read-only root, bounded temporary
storage, memory and CPU, models mounted read-only and validated by SHA-256,
and a private versioned Unix socket. Only the queue worker mounts the socket.
No runtime fallback to the vulnerable media path.

The **qualification-only** Compose override deliberately removes all published
ports, uses a fresh project and fresh DB, object storage and socket volumes,
and has an internal application network. The test launcher ignores .env and
inherited application credentials. It verifies immutable local app/native
IDs and runtime restrictions before starting any service. It uses pinned
public audio, creates a disposable workspace/API key, exercises actual HTTP
upload, PostgreSQL queue, MinIO, ASR, report persistence and byte-range playback. The multilingual-small public phone diagnostic produced 470 words across 169.169 seconds, but the legacy turn grouping collapsed continuous speech into one turn. The native adapter now bounds turns to 20 seconds and stores actual decoded duration, including after reanalysis/speaker rename. The fixture check requires more than 300 words, measured duration, multiple turns and persistence after reanalysis.

## Current evidence and release blockers

The previous native prototype passed its ARM64 scan (zero findings at the time
of scan) and app-only high/critical gate, seven media types in the local fixture
suite, malformed-frame rejection, English reference comparison (329/332 exact
words, maximum 220 ms timestamp difference on the pinned 110-second sample),
and rejection of 600 seconds of silence. A 550-second repeated public speech stress test preserved all five intervals (331/329/331/329/332 words), last timestamp 549.976s; a 660-second speech input was rejected (not truncated). These are **not** guarantees of
general transcription quality or of release security over time.

The existing product accepts 500 MiB uploads, including long Zoom/Meet
recordings. The short RCASR001 protocol accepts only 64 MiB and 600 seconds, with a
120 MiB decoded PCM bound. The explicit native_ct2_long qualification path
(RCASR002) accepts up to 500 MiB / 7200 seconds / 1 GiB decoded PCM with
a private empty disk-backed directory. It reads at most 240 seconds plus
8 seconds of context on either side, uses phase-cached sinc resampling and
two-word timestamp seam reconciliation, and checks stereo identity in bounded
quarter-second windows without loading entire channels. V2 averages genuinely
duplicate channels into a single logical speaker, preserves distinct channels,
and rejects ambiguous partial overlap. The original audio is retained unchanged. It fails closed if time, size, space, seam
or format constraints are exceeded. The earlier draft Compose selected this protocol explicitly; the current draft selects the separate V3 protocol below. The running production stack is unchanged.
CI additionally exercises 660 seconds of repeated spoken material, a
990-second upload above the original 64 MiB limit and a sparse exact 500 MiB
upload with real speech at both ends. The V2 two-hour and decoded PCM cap did not cover long compressed media. V3 implements bounded streaming normalization; its full high-rate 8-hour and exact 500 MiB tests must pass before release.
A production rollout must add a validated spool quota/cleanup policy
and further representative content tests. The new fenced claim heartbeat
(migration 0028) preserves active multi-hour attempts; expiry/reclaim and
stale-write rejection are covered by real Postgres tests. Optional mono diarization is unsupported. The tested
native multilingual-small model was 66% WER on five Hindi/Hinglish clips;
automatic language detection accepted only two of five. The previous production default
provider is multilingual small, not tiny.en. Legacy users can select additional
model sizes/languages. Do not deploy this candidate or shrink user-facing limits
to make CI green.

Release is held until all of the following have evidence:

- Bounded long-recording decoding/inference across current supported sizes,
  durations and sample rates, including spoken material and seam/timestamp
  correctness, with a realistic shared ARM64 host memory/latency budget.
- Representative same-model multilingual and mixed-language comparisons,
  supported-format behavior, and a verified solution for configured speaker
  diarization instead of silently disabling it.
- Exact candidate IDs linked to source revision, all source/dependency audits,
  both runtime image scans at their existing strict thresholds, complete app
  tests, and an actual upload/queue/storage/playback smoke.
- Production controller changes that atomically validate/switch API, worker
  and native sidecar plus the original and new configuration, preserve DB,
  object storage and existing model cache, and refuse automatic rollback
  if migration fingerprints or actual applied versions differ. The existing
  two-role controller must not auto-deploy this candidate.
- Review of real **nonsecret** deployment settings, compatibility and host
  resource headroom. Production changes require a separate authorization.

## Reproduce in a disposable environment

The required Docker CI builds and scans the exact ARM64 images and runs
the isolated production Compose qualification. Reproduce the build on a
Linux ARM64 machine with Docker, curl, Python and Rustup; follow the pinned
steps in [.github/workflows/ci.yml](../.github/workflows/ci.yml), from the
locked Rust decoder and downloaded asset hashes through the reference donor
and native pipeline build. The canonical app Dockerfile is
`services/api/Dockerfile`. Tag the local app image `replaycue-app:local`
and native image `replaycue-native-pipeline:local` for a disposable dev stack,
or use exact local image IDs for qualification. To reproduce with separately built,
revision-labeled **local IDs** and the pinned test assets:

    python3 scripts/native_release_preflight.py REV APP_SHA256 NATIVE_SHA256
    bash scripts/qualify-native-release.sh APP_SHA256 NATIVE_SHA256 ASSETS english en

The asset directory must contain the unchanged public phone.ogg and jfk.flac
SHA-256s checked by the smoke test, the pinned model files under model/, and vad.onnx.
For a local rollback rehearsal with the pinned multilingual small model
and an independently verified prior local image:

    bash scripts/qualify-native-release.sh APP_SHA256 NATIVE_SHA256 ASSETS multilingual-small en LEGACY_SHA256

The optional rehearsal compares migration hashes for both images with
actual schema_migrations rows, stops all three candidate roles, removes the
native overlay, and uses the exact legacy image and original provider against
the same disposable DB, storage and cache. It verifies prior transcript/audio
and requires a new upload to succeed. It never authorizes production rollback.
If any assertion fails the script refuses or reports the failure; only its own
fresh qualification project is cleaned up.

The required CI / docker-build now builds the canonical app image and the native
image, runs the V1/V2 protocol and real production Compose qualification, and
scans the exact runtime IDs at their existing high/critical and stricter
medium-or-higher thresholds respectively. No check names, thresholds, suppression
lists or repository settings have been relaxed. Python is a disposable build/test
reference only; the old FFmpeg service is not in the candidate image.

### Opt-in long protocol

    bash scripts/test-native-long.sh NATIVE_SHA256 APP_SHA256 ASSETS
    # Add --full-limit on a host with sufficient private Docker disk capacity.

The short and extended services use distinct request magic values and the
same validated response schema. The app retains its explicit legacy Python provider for non-container historical use;
the draft release Compose uses V3. No automatic fallback. A fresh 0700 spool volume is required
and a 128 MiB free-space reserve is enforced in addition to the upload and
decoded bounds. The local/CI test cleans its own fresh volumes; a production
crash/restart policy is still required before enabling the long service.

### Long-running claim recovery

The immutable claimed_at is the attempt fence. A separate nullable heartbeat
column is renewed every 30 seconds on its own pooled connection while audio
processing blocks. Freshness uses the database clock and a two-hour expiry;
expired claims cannot renew, persist results, fail another attempt, or attach
recordings. Remote recordings use unique per-attempt object keys so an obsolete
worker cannot overwrite the winner. Known rejected objects are cleaned up;
uncertain storage/DB commits are preserved for operator reconciliation.
Migration 0028 is additive but changes the release fingerprint, so the old
automatic exact-image rollback planner must refuse across it. Do not deploy
the migration without the reviewed rollout/restore plan.

### V3 high-rate / eight-hour candidate

RCASR003 is independent of V1/RCASR002, with up to 500 MiB compressed input,
8 hours of measured source audio, 2 GiB maximum normalized 16 kHz channel
PCM, and a six-hour application inference deadline. The decoder uses a
packet-bounded 96-tap polyphase sinc resampler with continuous filter history
and exact source-frame accounting. The output cap is also constrained by the
actual private-spool free space, retaining a 128 MiB reserve. Neither high-rate
source PCM nor an entire recording is held in memory. Larger or unsupported
inputs fail without returning partial transcripts. No unlimited duration
claim is made for extremely low bitrate files. A practical per-service spool
quota and crash reconciliation still need host qualification.

The required Docker check exercises a 990-second 44.1 kHz stereo FLAC with
public speech at both ends, the real V3 app/DB worker and both strict scans.
The dedicated native workflow additionally exercises 8 hours of the same
high-rate stereo source and a separate exact 500 MiB recording. The old V1
and V2 checks remain. Host-only FLAC encoding creates test fixtures; neither
encoder nor FFmpeg is part of the runtime. Local Rust stream/limit tests and
actual 44.1 kHz Ogg/FLAC normalization passed; full Linux CI must still run.
