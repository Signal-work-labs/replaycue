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

### Multilingual evidence (research, not language quality certification)

The native multilingual engine resolves the 99 language tokens from the
SHA-256-pinned Whisper vocabulary, validates explicit language selection, and
uses Unicode token boundaries for scripts without consistent word spaces.
Adjacent short VAD spans are grouped for multilingual context; the existing
English-only path is unchanged. Auto detection retains its confidence gate
and can still confuse related languages.

Nine deterministic public [Google FLEURS](https://huggingface.co/datasets/google/fleurs)
test utterances (CC BY 4.0), taken from the pinned
[FluidInference extraction](https://huggingface.co/datasets/FluidInference/fleurs-full/tree/1cca811bb8ea4d370345f108f00518167040282c),
were evaluated in both forced and automatic modes. Fixture hashes and
references are in `experiments/native-ct2-asr/fleurs-fixtures.json`.
Actual ARM64 native small-model image 57adef0 processed all 18 clips.
An independent legacy faster-whisper reference used the same small model
and raw 16 kHz PCM on Apple Silicon. WER for Hindi/French, CER for Japanese:

| Language | Native forced/auto | Legacy forced/auto |
|---|---:|---:|
| French (109 words) | 11.0% / 11.0% | 9.2% / 9.2% |
| Hindi (93 words) | 50.5% / 67.7% | 55.9% / 71.0% |
| Japanese (162 characters) | 11.7% / 11.7% | 12.3% / 12.3% |

A third Hindi clip was identified as Urdu by the legacy auto model and
returned comparable incorrect text in the native auto result. Explicit
Hindi performed better, but absolute accuracy remains unqualified.
The pinned upstream
[medium model](https://huggingface.co/Systran/faster-whisper-medium/tree/08e178d48790749d25932bbc082711ddcfdfbc4f)
reduced forced Hindi WER to 36.6% on the same three clips in the legacy
reference, but reached 2.55 GB process RSS and was very slow on this
contended Mac (one 13.8 second clip took 415 seconds). The incomplete
automatic medium experiment was stopped. It is not shipped or proposed
as a new default. Broader representative meeting/code-switch evaluation
and an accurately aligned, resource-bounded Indic model are still required.

### Mono speaker diarization feasibility, not shipped

On the Mac, the official [Sherpa ONNX v2.0.4](https://github.com/k2-fsa/sherpa-onnx/releases/tag/v2.0.4)
native executable with the published Pyannote segmentation 3.0 ONNX model
(hash 220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079,
MIT/CNRS) and WeSpeaker ResNet34 embedding model
(hash 6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8)
correctly produced two anonymous speaker labels over four alternating
intervals from a 46.4-second mono recording. The source audio combines
the pinned JFK recording and pinned FLEURS French read speech, with one
second of silence between existing recordings. Repeated voices retained
their labels; inference took 20.5s on two threads. The alternative ERes2Net
embedding split the same repeated voice into an extra label, so it was
not selected. This controlled proof is not meeting DER/overlap coverage,
not a production service, and not an identity-recognition use. Reproducer:
`experiments/native-ct2-asr/diarization-research.py`.

The stable Linux ARM64 release archive has SHA-256
e17a7c8a8871863f7d6ea5521d33b1ac9700dbf5ee131772834fbe17a1eced4e;
it ships a separate ONNX Runtime 1.28.2 and a binary that embeds other
native code. Source OSV checks for Sherpa commit
4d40f91e0ddedf4bc7937aee5a2ca5862785a745 and ONNX Runtime commit
33ca9628233dc8f002435e868d4c2e9f82766ca1 returned no matches at this check;
that alone does not establish the complete embedded dependency inventory.
The existing native inference image stays unchanged. Before integrating,
pin and audit the full native source/binary closure, scan the exact ARM64
artifact with the unchanged medium gate, validate multi-speaker/overlap
word assignment and bounded long-call clustering/recovery. Configured
legacy mono diarization remains a hard release blocker, never silently
disabled.

### Crash recovery and controller hold

V3 uses exclusive directory locks and a checked, non-recursive abandoned
spool cleanup. It verifies all entries before deletion; unknown files, links,
wrong owners/modes and active sockets fail closed. Only files with exact
known decoder/upload temporary names under native-owned private directories
are eligible. CI includes a real SIGKILL during a partial public-fixture
upload and subsequent processing, a stale socket, unknown-entry refusal,
and concurrent-service rejection. The root-owned init service only
provisions an empty mount or validates existing ownership; it never deletes.

`scripts/native_cutover_plan.py` validates a sanitized offline receipt for
the three-role switch, prior/candidate volume identities, the additive 0028
migration, current applied versions, drained and held service, restored backup,
resource headroom and exact-revision qualification. It never executes a task
or grants deployment authorization. Host controller adoption is still a
separate operator-reviewed change under the existing shared lock.

The dedicated Linux diarization proof builds a separate, hash-pinned artifact
with only the official CLI and its bundled ONNX Runtime, checks the two upstream
commits and the exact package inventory/linkage and scans at medium+ before
processing the public 46-second mono fixture. It is never the app runtime.
Additional embedded source provenance, longer recording/clustering and
overlap/word alignment parity remain mandatory before shipping.

### V4 worker, Hindi screening and restoration rehearsal

RCASR004 is an explicitly isolated worker overlay, not the production Compose
default. The helper uses fixed-memory 120-second windows and anonymous
within-recording speaker clusters; unsupported words receive an explicit
Unknown speaker label. The real V4 upload and report test checks label
continuity across a 120-second boundary. The local 46.4-second public-speech
fixture across deliberately short 12-second windows retained two clusters
(approximately 243 MB peak RSS on Apple Silicon); actual Linux derivative
security and worker results must come from the exact new CI head.

The Hindi-specialized official Collabora model is forced Hindi only; the
screening test compares nine pinned FLEURS utterances against multilingual
small, with no rejected utterances, a <=30% WER threshold and >=20% relative
reduction. It remains a research candidate and does not qualify Hinglish.

The actual restoration drill runs two disposable, internally networked
Compose projects. It applies the exact predecessor migrations up to 0027,
seeds fictional state and a licensed public speech recording, obtains a
PostgreSQL custom-format dump and downloads the object from MinIO, creates
a checksum manifest, restores into separate fresh volumes, compares prior
schema/rows/transcript/recording bytes, and applies 0028 exactly once.
It verifies a surviving queued claim uses the new heartbeat field.
The live controller remains untouched.

For operator cutover: the offline receipt must now bind CI and qualification
to the exact three image IDs and Compose fingerprint, with an explicit
incumbent diarization mode and qualified matching provider/mode. A legacy
pyannote configuration cannot silently become an unlabelled V3 worker.
A CI backup rehearsal does not substitute for an independently restored,
verified live backup. Keep the application held under the controller lock,
drain writes/jobs, measure RAM and disk, stage exact images and verified
models, and review the live receipt before any coordinated switch. Do not
restore into the live database or resume traffic automatically on a failure.

### Dec 24 real conversation and native source closure (release hold)

The hash-pinned opaque ARM64 Sherpa v2.0.4 archive was examined without
executing it. Its exported/local ELF symbols include the embedded
`knf_kiss_fft*` family; upstream CMake pins KissFFT at
`febd4caeed32e33ad8b2e0bb5ea77542c40f18ec`. Exact-commit OSV checks
found CVE-2025-34297 and CVE-2026-41445. The first is specific to 32-bit
architectures; neither finding is suppressed, and the second remains a
release concern. The green earlier image scan did not establish source
closure. The opaque vendor diarization experiment is superseded, not shipped.

The new source candidate starts from the exact upstream Sherpa commit and
pins all 11 direct declared CMake dependencies plus nested Eigen. KissFFT
is pinned to [8a8e66e](https://github.com/mborgerding/kissfft/commit/8a8e66e33d692bad1376fe7904d87d767730537f),
which is a verified descendant of the two upstream fix commits
[1b083165](https://github.com/mborgerding/kissfft/commit/1b08316582049c3716154caefc0deab8758506e3)
and 8a8e66e itself. The replacement archive SHA-256 and 14
source-commit audit inputs are in `sherpa-source-lock.json`. The current
check matched no OSV advisories for those pinned inputs. This is not an
attestation of every embedded dependency in the vendor ONNX Runtime wheel.
The source recipe builds Sherpa with no network, disables unused demos,
websocket, TTS and Python bindings, and links against the already pinned
candidate ONNX Runtime 1.32.0 (one copy). Its exact image must still pass
the unchanged medium-or-higher scan, synthetic worker smoke and real
conversation screen. No production configuration changes.

The [Voice Arena Monsoon Hindi](https://huggingface.co/datasets/VoiceArena/MonsoonASR-Open-ASR-leaderboard-hi-IN)
(CC BY 4.0) diagnostic selects 24 utterances from distinct speakers before
inference, 215.79 seconds of spontaneous conversation. It uses the
upstream `voi-oiwer` 0.1.5 metric against accepted orthographic variants,
counting failed clips as deletions, and never logs reference text, recordings,
demographics or speaker identities. The x86 C++ core diagnostic (direct
16 kHz PCM, not the ARM64 wire/worker) on the existing specialized Hindi
model gave 171 errors/620 reference words (27.58% OI-WER), six rejected
utterances due to timestamp bounds. The investigative timestamp-suppression
retry performed poorly and was rejected; it is not included in the code.

The overlapping [AMI Meeting Corpus](https://groups.inf.ed.ac.uk/ami/download/)
(CC BY 4.0) fixture uses the initial 360 seconds of EN2002a, original
manual annotations v1.6.2 and an explicitly pinned headset-mix mirror.
It contains 110 annotated turns, four reference speakers, 88.73 seconds
of overlap. The x86 vendor-helper control, at the existing 120-second
windows, returned six known clusters and 73.12 seconds Unknown; no-collar
frame DER was 43.99% overall and 69.61% on overlapping speech. It took
342 seconds on the contended diagnostic host and peaked at ~321 MiB RSS.
These findings block release despite the prior synthetic continuity success.
Speaker identities are never inferred. This is one real meeting, not a
complete benchmark. `conversation-quality.py` reruns these independent
screens on exact source-built ARM64 candidate images; the quality gate fails
if the no-rejection/accuracy/overlap thresholds do not hold. Broader
conversational and long meeting data remains necessary even if they pass.

The offline cutover receipt now requires source images/volumes/config
bound to the actual backup, a DB dump hash, independent restore-report hash,
object inventory verification, and correctly ordered UTC hold/capture/
restore/observation timestamps. It also explicitly binds representative
meeting, overlap and native provenance reports to the candidate revision,
images and configuration. These are sanitized operator assertions; they
are not a live backup or authorization. CI's synthetic restore is unchanged.
No production credentials, accounts, live recordings or databases were
accessed, no live backup restored, and no production deployment is authorized.
