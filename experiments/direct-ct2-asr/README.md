# Direct CTranslate2 transcription experiment

**Non-production validation only.** This separate draft is based on the
security candidate, not the whisper.cpp experiment. It contains neither
whisper.cpp inference nor PyAV/faster-whisper runtime imports. Existing
ReplayCue API, workers, production requirements and deployment are unchanged.

## Measured results (2026-12-23, Apple M4)

All seven synthetic format tests passed in a network-denied sandbox: WAV,
MP4/AAC, M4A/AAC, MP3, FLAC, WebM/Opus, Ogg/Opus. Both channel-separated
speakers' words matched the known test phrases in all stereo recordings;
mono recordings contained the first speaker only. The same pinned
tiny.en model in the existing PyAV + faster-whisper implementation
misheard "buyer" as "bio" on six recordings; direct inference recovered it
all seven times. This demonstrates the pipeline, not general accuracy.

| Metric | Measured |
|---|---|
| Local tests | 12 passed including real public speech sample and silence |
| Fixture formats | 7/7 actual inference passed |
| Second channel expected onset | 6.0 s |
| Direct onset, WAV/FLAC | 5.798 s |
| Direct onset, M4A | 5.83 s |
| Existing baseline onset | 5.65 s |
| Maximum corresponding word-start delta vs baseline | 0.212 s across the seven fixtures |
| Local wall time, about 10.5 s synthetic clip | 0.62–1.00 s (model loaded each run) |
| Local peak RSS | 361–369 MB |
| Exact dependency/native/artifact OSV queries | 58, zero matches |
| FFmpeg dynamic linkage in checked Mac binaries | None observed |

The public Whisper JFK fixture (11s), unlike a split telephony recording,
contains virtually identical speech on both stereo tracks. Blindly
labeling channels as different speakers duplicated the entire transcript.
The candidate now rejects near-duplicate stereo tracks and requires an
explicit mono mix; the actual test succeeds in that mode. That heuristic
is not a replacement for general diarization.

## Architecture and provenance

File → pinned Symphonia 0.6.1 and optional libopus 1.6.1 adapter → bounded
PCM channels → band-limited resampling → Silero VAD (timeline preserved
rather than concatenating away silence) → NumPy Whisper log-Mel features →
CTranslate2 4.9.4 CPU INT8 generation and native token alignment.
The independent 21-package lock is extracted from the existing hashed
ReplayCue ASR lock. Voice activity uses the official MIT-licensed
[Silero VAD v6.3 16 kHz ONNX artifact](https://github.com/snakers4/silero-vad/blob/63d4a2a7bfce8cd9bb39ed8fa0afcb5236d73e01/src/silero_vad/data/silero_vad_16k_op15.onnx)
(Silero Team), pinned by exact commit and SHA256. It uses sequential
512-sample windows with recurrent state and 64-sample context, reset per
recording/channel. No faster-whisper wheel or Torch is used.

Model: [Systran/faster-whisper-tiny.en immutable revision](https://huggingface.co/Systran/faster-whisper-tiny.en/tree/0d3d19a32d3338f10357c0889762bd8d64bbdeba).
All four files' SHA256 values are verified before model loading by
`direct.py`. The exact upstream ONNXRuntime, CTranslate2, tokenizers,
NumPy, and libopus commits are audited separately alongside package
locks. Source-tag checks do not prove equivalence of all bundled wheel
or vendored native code. No known OSV match is not a security guarantee.
The public fixture is pinned to the [official OpenAI Whisper test asset](https://github.com/openai/whisper/blob/86098128c0b4f24f0e2aa2994de830614b474227/tests/jfk.flac)
and hash-checked in CI. Models, binaries, fixture files and virtual
environments remain outside Git.

## Reproduction and remaining release gates

See `.github/workflows/ct2-experiment.yml`: a separate ARM64 Linux job
builds the Rust decoder and pinned Ubuntu candidate; checks dynamic linkage;
runs actual inference with a non-root user, read-only filesystem, no
network/capabilities and memory/process limits; scans the exact candidate
image with Grype (medium or above blocks). Independent OSV audit fails on
every advisory, malformed response or network error.

Local validation passed, but ARM64 container CI and image scan must finish
before this is even considered a secure candidate. Important gaps:

- The POC only supports tiny English. Its file entry point is now
  bounded to ten minutes and 120 MiB decoded PCM, whichever is reached
  first; high-rate stereo may reach the byte limit sooner. At the
  inference layer, long speech uses bounded (at most 28 seconds)
  overlapping chunks. Neighboring
  hypotheses must agree on two nearby words and permit a non-overlapping
  timestamp splice; ambiguous joins fail closed. This has not established
  long-call word accuracy or general seam reliability. The existing
  default is multilingual small. Longer-than-ten-minute recordings,
  continuous-speech accuracy at the maximum budget, multilingual model
  parity and representative evaluation are still unvalidated.
- The prototype emits word timestamps rather than the full production
  transcript/coaching workflow. Test full evidence timing, word splitting,
  overlap, long-form seeking, provider recovery and optional mono
  diarization. Stereo channel assumptions need explicit provider metadata.
- Require actual ARM64 throughput/peak memory with the intended model and
  load, signed artifact provenance/native wheel component inventory,
  independently verified hardening, security scans, and rollback.
- No cloud API, real user data, existing deployment, feature settings or
  production migration touched.

The prototype demonstrates that replacing the PyAV-dependent wrapper
is feasible without switching Whisper architecture. It is a credible
next integration path, not a production-ready implementation.


## Added voice activity and seam regressions (2026-12-24)

The previous detector retained only 0.982 seconds of a 110-second
phone-quality speech interval in a prior whole-recording VAD diagnostic.
With v6.3, the current regression resets state and runs on the extracted
110-second interval; on Linux x86_64 it retained 109.342 seconds and
produced 331 monotonically timed words after reconciliation. Silence
and state reset passed. This is not a word-error-rate evaluation.

Fixture: Pete Trabucco, [“DayBreak” with Jay Young on the USA Radio
Network](https://commons.wikimedia.org/wiki/File:%22DayBreak%22_with_Jay_Young_on_the_USA_Radio_Network.ogg),
[CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/).
The hash-checked original Ogg (SHA256
`4aa8dbc00718617339a95f41727d74ae44db1df1e89ca781ecb23636de25224d`)
is decoded by the locked Symphonia decoder inside the isolated test,
then trimmed to the 27–137 second interval and resampled to mono 16 kHz
PCM using the candidate's own resampler. Neither the original nor
derivative is committed; the derivative follows the same license.
No FFmpeg is required for this regression. The CI tests measure coverage, reset,
silence, chunk coverage, seam reconciliation, and monotonic word
timestamps. They do not certify an accurate transcript, multilingual
support, speaker labels, or production readiness.

The strict native and container security gates remain unchanged. The
last ARM64 runtime scan had 65 distinct medium OS advisories, no high or
critical advisories; this change does not resolve those advisories.

## Wolfi ARM64 runtime candidate (separate experiment)

The original Ubuntu runtime failed the unchanged medium-or-higher
Grype gate with 65 distinct medium OS advisories. The first complete
Wolfi Python 3.12 image retained six medium advisories (five Python,
one SQLite), zero high/critical; the actual offline ARM64 suite passed
16/16. A base-only scan of the official Wolfi Python 3.14 package
`3.14.11_git20261223-r0` returned one medium SQLite advisory and no
high/critical findings. The existing runtime lock includes ARM64 CPython
3.14 wheels for CTranslate2, ONNX Runtime, NumPy and tokenizers.

The candidate pins the ARM64 Wolfi base manifest digest and direct
vendor packages, with repository signatures left enabled. The 42-entry
`wolfi-arm64.lock` records the entire resolved APK package closure;
the build fails if any package differs. APK records remain intact for
vulnerability analysis. The build-only virtual environment installs
hash-locked tools; the separate runtime environment installs only the
hash-locked runtime dependencies and is copied to the final image.
Wolfi's own `py3-pip-wheel` package remains in the APK database because
it is a vendor dependency. The runtime virtual environment contains
neither pip, setuptools, PyAV nor faster-whisper.

CI runs the same decoder and actual speech fixtures with the container
network disabled, non-root, read-only, dropped capabilities, and
constrained resources. Since Wolfi does not ship ldd by default, the
verification uses the glibc loader's --list mode for each native
library. It rejects missing libraries and any FFmpeg linkage.
The strict medium+ scan remains mandatory with no exceptions.
The legacy Ubuntu Dockerfile remains a reference, but the experimental
workflow on this branch builds only the Wolfi candidate. The standard
production CI is not changed: its inherited PyAV/FFmpeg image remains
blocked. The SQLite package is not yet fixed; update the vendor package
and reviewed lock only through a separate change, then rerun the full
scan and parity tests. No provider wiring, server changes or release.

Local ARM64 Docker validation on the Mac, 2026-12-24:

| Exact image | Distinct critical | High | Medium | Offline regression |
|---|---:|---:|---:|---|
| Ubuntu (PR #80 CI) | 0 | 0 | 65 | 16/16 |
| Wolfi Python 3.12 | 0 | 0 | 6 | 16/16 |
| Wolfi Python 3.14 | 0 | 0 | 1 | 16/16 |

Python 3.14 final image ID
`sha256:dced12deb5c48e120395eee3dc31a505f9bcf645cafb1ecfa822bedbed704990`,
259,495,587 bytes, ARM64; 16 tests completed in 38.164 seconds, including
actual public phone-speech inference and original decoder tests. Loader
checks found no FFmpeg links or unresolved native dependencies. Grype
0.124.0, freshly updated database: one medium
[SQLite CVE-2026-152923](https://osv.dev/vulnerability/CVE-2026-152923)
and one negligible Python CVE-2026-19552. The exact image scan still
returns exit 2 at the existing medium gate. No advisory was suppressed.
The unmodified production image still has its inherited FFmpeg findings.


## Bounded longer file input (2026-12-24)

The direct experimental entry point now sends the decoder explicit
`--max-seconds 600 --max-pcm-bytes 125829120` parameters. Decoder hard
limits remain and legacy two-argument invocation is unchanged. Known
overlong or over-budget declared media is rejected before opening PCM
outputs; decoded packet counting independently enforces both limits
before writing each packet. Failed decode returns no success metadata
and the caller's private temporary directory is removed. The Python
caller validates metadata again before reading, reads PCM in bounded
blocks, checks truncation, computes stereo similarity in blocks, and
bounds output words and timestamps. It still buffers a limited
recording in memory; it is not a streaming unlimited-length worker.

The previous 110-second regression now decodes the pinned source,
writes the original PCM interval to a private WAV, then calls the same
file-based `transcribe()` entry point, including the bounded decoder,
resampler, VAD, and actual CTranslate2 word-alignment path. The full suite
contains 22 tests, including exact duration/PCM boundaries, invalid
limits, corrupt decoder PCM, and rejecting over-budget metadata before
allocation. The CI maximum-budget test creates a temporary ten-minute
48 kHz stereo silent WAV outside the container and runs real decode,
resample and VAD under 1 GiB memory, 2 CPUs, 128 MiB temporary storage,
non-root, no network, and a read-only root. Silence must produce no
transcript; resource usage is logged. This does not establish accurate
ten-minute speech transcription or production readiness.

Mac ARM64 Docker validation: all 22 tests passed (102.701s with
concurrent test load). The final stress image
`sha256:8307e07bef774aa47913a28875040b8d4dde13fee0bfdbc4313d6b62969f97d4`
processed the maximum ten-minute stereo silence in 175.314s, returned
the expected no-speech result, and logged self peak RSS 474164 KiB and
container-wide peak 672976896 bytes (~642 MiB), below 1 GiB. The strict
Grype scan of this exact image still reports only SQLite
CVE-2026-152923 (medium) and Python CVE-2026-19552 (negligible), zero
high/critical. No FFmpeg linkage or missing shared libraries. No
production provider or deployment changes.

## Preliminary English/Hindi quality evaluation (2026-12-24)

This branch is **research only**. The default English-only model is
unchanged. Explicit experimental modes select hash-verified Systran
[ tiny multilingual](https://huggingface.co/Systran/faster-whisper-tiny/tree/d90ca5fe260221311c53c58e660288d3deb8d356)
or [small multilingual](https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120).
Explicit English or Hindi prompts include the transcribe token; exploratory
auto mode detects language per VAD clip and fails closed for unsupported
languages or top confidence below 0.5. This is not a validated confidence
threshold, not within-utterance code-switch language identification, and
not a supported production feature.

Byte-split Unicode tokens are grouped only after yielding valid decoded
text; the full token decode must match exactly. Seam reconciliation
preserves Unicode combining marks (including Hindi vowel signs).
No language-specific word-boundary accuracy is certified.

The five fixed, public Hindi Common Voice subset test utterances include
one Hindi/English brand-name utterance. Source:
[CC0 Hindi ASR 1k](https://huggingface.co/datasets/dhruvkys/hi-asr-1k/tree/46992089b3da520258998070658f72e43c4d8be6/test)
(test clips cv_000801–cv_000805). See `multilingual_eval.py` for hashes,
reference normalization and edit distance. These five read-speech clips
are not representative meetings or a statistical benchmark. Romanization
and transliteration count as word errors against the original script.

| Evaluation | Errors / reference words | WER |
|---|---:|---:|
| Direct multilingual tiny, forced Hindi | 49 / 47 | 104.3% |
| Direct multilingual small, forced Hindi | 32 / 47 | 68.1% |
| Existing faster-whisper 1.2.1 wrapper, same small model, forced Hindi | 30 / 47 | 63.8% |
| Direct tiny, JFK English control | 1 / 22 | 4.5% |
| Direct small, JFK English control | 0 / 22 | 0% |

Direct runs used the exact previous ARM64 Wolfi image
`sha256:8307e07bef774aa47913a28875040b8d4dde13fee0bfdbc4313d6b62969f97d4`,
with the experimental code bind-mounted read-only, no network,
1 GiB RAM, two CPUs, and no extra dependencies. The small model took
14–28s per short Hindi clip and reached ~1 GiB container-wide peak
(including model file cache); peak process RSS ~619 MiB. Tiny returned
Romanized or translated text instead of reliable Devanagari. Small
returned Devanagari but frequent lexical errors; exploratory detection
rejected 3/5 clips for small and 2/5 for tiny. The existing wrapper used
the identical model and the native decoder's PCM on Apple Silicon,
four CPU threads, no network, and no VAD filtering. On full padded
Audio features, the direct and existing log-Mel calculations had
zero observed max absolute difference. Those platform and VAD
differences prevent a claim of exact provider parity.

**Decision:** do not promote either model for Hindi or code-switch
transcription on this evidence. Use a larger representative licensed
evaluation set, select a better multilingual/Indic model using measured
accuracy and bounded resources, then validate real calls and speaker
alignment. Do not raise the memory budget or weaken the existing
security gates. The SQLite and legacy FFmpeg security blockers are
unchanged. No production wiring, merge, deployment or customer data.

To reproduce, acquire the four named model files from the immutable
model revision above (no remote model code), the five MP3s and
`metadata.tsv` from the pinned dataset, and the existing JFK/VAD
fixtures. Store the MP3s as `hi-801.mp3` through `hi-805.mp3`; do not
commit audio/model assets. With the previous candidate image ID available
locally, mount this experiment directory and assets read-only:

```sh
docker run --rm --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --memory 1g --cpus 2 --pids-limit 128 \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=128m \
  --mount "type=bind,src=$PWD,dst=/review,readonly" \
  --mount "type=bind,src=$ASSETS,dst=/fixtures,readonly" \
  --workdir /review "$CANDIDATE" python multilingual_eval.py \
  --assets /fixtures --model /fixtures/model \
  --model-kind multilingual-tiny --decoder /usr/local/bin/replaycue-audio-decode
```

Use `multilingual-small` with its own pinned files for the small model.
Rejected clips are counted separately, never treated as zero errors.
WER is reported only over accepted utterances; a mode with a rejection
cannot be called equivalent to a fully accepted run.

The modified code passed all 24 existing and added offline ARM64 tests
(37.604s), including the existing 110-second English test, split UTF-8
token reconstruction, and rejection of a Hindi seam with different vowel
marks. Rerunning the saved evaluator on tiny reproduced the same forced
Hindi, auto-rejection, and English-control results exactly.

## Isolated application/ASR integration candidate (not a release)

`services/api/Dockerfile.app-only` is a separate, clean build, using the
same Ubuntu digest, signed updates, Python 3.12, user 1000:1000, static
frontend and a 39-package hash-locked subset of the original 58-package
ASR lock. No PyAV, faster-whisper, CTranslate2, ONNX Runtime, NumPy, or
tokenizers are installed in the application image. No package inventory
is removed or hidden. The standard production Dockerfile, required CI
and deployment compose remain unchanged.

The existing queue-worker entry point chooses the ASR provider through
`create_worker_asr(Settings)`. Default is still `whisper`. Explicit
`CALLSIGHT_ASR_PROVIDER=direct_ct2` requires an absolute
`CALLSIGHT_DIRECT_CT2_SOCKET` path and refuses mono diarization rather
than silently dropping it. Missing/rejected/failed service calls do not
fallback or produce partial transcript evidence. The candidate sidecar
currently loads the pinned tiny English model only. It deliberately
rejects ambiguous duplicate stereo instead of inventing two speakers.

The sidecar supports no TCP/HTTP listener; it uses a single synchronous
Unix stream request at a time. Configure a dedicated socket-only volume
owned by inference uid/gid 65532:65532 and mode 0750. The app worker
runs as uid 1000 with supplementary gid 65532 and mounts the socket
volume read-only; the endpoint mode is 0660. Do not mount that volume
into the public API container. The inference container receives only
recording bytes and format code, not a call ID, workspace metadata,
SQL/S3/OAuth credentials, real filesystem paths, or external URLs.
No outgoing network; read-only root, no capabilities, pids/CPU/memory
limits, private temp storage. It refuses to unlink a pre-existing socket
and does not send decoder stderr or source content on error.

Bounds: 64 MiB encoded request, 600 seconds / 120 MiB decoded PCM,
16 MiB response, maximum 100,000 timed words, 60-second request-receive
deadline, 900-second caller deadline, 30-second response-send deadline.
The actual inference service is serial and may finish an in-flight job
after the app times out; production shutdown, timeout recovery and
worker concurrency still require stress testing. The protocol verifies
version, shape, finite in-range times, per-channel word order, speaker
metadata, duplicate JSON keys, trailing data and response limits before
turn splitting. The legacy turn/segment representation and evidence
analysis path remain intact. Do not call this a general diarization
solution or silently switch production to the English-only model.

The Python socket service described above is historical and no longer
packaged or supported as a candidate. Build the reference using the locked
decoder and model dependencies, then build the native sidecar and app-only
image. For the replacement offline smoke, use the same pinned public fixtures:

```sh
bash experiments/native-ct2-asr/build-pipeline.sh replaycue-ct2-reference
bash scripts/test-isolated-asr.sh replaycue-native-pipeline:local replaycue-app-only-experiment "$ASSETS" replaycue-ct2-reference
```

The Python reference cannot serve requests and is only used to produce
comparison fixtures and supply hash-verified binaries. It still has the
known system SQLite dependency. The native worker contains no SQLite;
the separate API/queue worker persists data in Postgres. The offline
candidate check exercises the actual service and scans the exact native
image with the unchanged medium+ gate.

The script creates only disposable test volumes/containers, prepares
the pinned 110-second phone fixture without FFmpeg, tests invalid,
silent and near-duplicate stereo rejection, then runs the actual queue
worker and rule-based analysis across the private socket with synthetic
DB/storage adapters. The worker calls the normal `complete_job` boundary,
but the test does not exercise a live DB, object store, customer
recording or deployed release. Optional local synthetic format fixtures
can be mounted via `REPLAYCUE_SYNTHETIC_FIXTURES`.

Historical Python candidate scans retained the high/critical application gate
and medium+ inference gate. The legacy image still has inherited high
FFmpeg findings. The old Python image retained unresolved SQLite advisories;
it is now a reference/donor only, not the inference service. This work is preparatory: production
compose/release preflight, immutable paired rollout, rollback,
speaker/long-call accuracy, multilingual parity, explicit limits in the
public upload UX, and end-to-end queue recovery must be verified before
promotion. No merge, settings changes, or deployment.

Local measured result, Dec 24, 2026 (exact ARM64 candidate images):
- App-only `sha256:05caae0b43c6fa7529e6d97b003d7b0f292fa625b977c3dbd20be00e94057a2f`,
  317,913,006 bytes. API loopback liveness, built assets, and signed-out
  private call 401 passed; 124 API tests passed (70 DB/S3 integration
  tests skipped locally); app lock pip-audit reports zero findings.
- Inference `sha256:61a98a8d74786a451c430823b486db4aa9eacbf3e58e42416de43edb142c4436`,
  259,515,829 bytes. Two isolated non-root containers passed a real
  110-second public speech queue-worker/analysis run with mocked storage
  and persistence, actual seven-format synthetic audio inference,
  silence/error/duplicate stereo rejection, and channel metadata.
  Sidecar peak cgroup memory 342,659,072 bytes (~327 MiB).
- Grype 0.124.0 with the refreshed database: application candidate
  **zero high/critical**, 65 medium, 7 low, 1 negligible distinct IDs;
  app high/critical gate passed. Inference candidate **two high,
  three medium, one negligible**; medium+ gate failed. SQLite
  CVEs 2026-154740 and 2026-154739 are high, 2026-154742,
  2026-154741 and 2026-152923 medium; no scanner-reported fixed version.
  Four findings are new since the earlier image scan; both candidate
  images must be rescanned using current advisory data before release.
  No FFmpeg findings in either image. Do not interpret a high/critical
  pass as absence of all vulnerabilities; no exception was applied.

The final exact sidecar image passed all 24 decoder/English/Unicode
regressions in 26.923s. Six targeted transport/provider tests and eight
subtests also passed. The final smoke without optional synthetic
fixtures (the CI invocation) again passed actual API HTTP health,
frontend assets, signed-out 401 and the 110-second queue worker flow.
