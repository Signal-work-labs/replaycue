# SepFormer WHAMR16k bounded qualification handoff (blocked; research only)

**No model inference has been run.** This source-pinned public-fixture harness
is separate from the already-measured paired mono comparison (#97), production
ASR and all release wire versions. It cannot change the speaker attribution
policy or authorize deployment.

## Why the probe is blocked on 1 January 2027

The official Apache-2.0 model card and exact inference-only artifacts were
verified; the build was pinned to CPU wheels and its Python dependency closure
was audited. The container's **fresh local medium-and-higher Grype gate
failed**, so no model weights were loaded, no audio was separated, and no
held-out fixture was consumed. Actual scan-only execution of
`guarded_probe.py` refused the failed image. No scan or threshold was bypassed.

| Environment / manifest | Result |
|---|---|
| Official Python 3.12 slim Debian ARM64 manifest `94f81d83…`, exact inspected research image `fff67d17…` | 2 critical, 68 high, 120 medium Grype matches, including unpatched Perl CVE-2026-151128/151129, SQLite, OpenSSL, libc/GCC and other OS/interpreter issues. Counts are package/advisory matches, not unique CVEs. |
| Official minimal Chainguard Python ARM64 manifest `fa96f6ba…`, created 31 Dec 2026 | 2 high + 3 medium, all sqlite-libs 3.55.0-r0: CVE-2026-154740, CVE-2026-154739 (high), CVE-2026-154742, CVE-2026-154741, CVE-2026-152923 (medium), vendor fixes not published in the scanned DB. |

Grype v0.124.0, official [release](https://github.com/anchore/grype/releases/tag/v0.124.0),
database built 2027-01-01 06:21:09 UTC, valid schema v6.1.11. The official
Wolfi aarch64 package index had sqlite-libs 3.55.0-r0 as latest and
python-3.15-base required libsqlite3.so.0. Do not remove package records or
libraries underlying the vendor Python build. See `blocked-evidence.json` for
image IDs and numeric receipts.

A **qualified official CPython 3.12 ARM64 base** is required for the included
exact wheel lock. If a patched Wolfi Python 3.15+ base becomes available, do not
reuse incompatible cp312 wheels: resolve a new complete CPU-only hash lock,
audit it and scope-qualify its versions and the resulting image. The
alternative is a separately qualified, reproducible SQLite-free conversion
environment to build a source-verified fixed-window ONNX graph, then native
ONNX Runtime inference under the existing app security gates. No such
conversion environment or ONNX graph has been qualified here.

## Additional ARM64 base screening (1 January 2027, 18:25 UTC)

The current official Wolfi ARM64 APK index still ends at sqlite-libs
3.55.0-r0. The newly patched Alpine SQLite package is musl-based and is not
a supported replacement for Wolfi's glibc Python dependency or the locked
manylinux wheels. Two other official CPython 3.12 base images were screened
with the same fresh Grype 0.124.0 database (built 06:21:09 UTC) and unchanged
medium+ gate:

| Official ARM64 base | Evidence | Result |
|---|---|---|
| Docker Hardened Image `dhi.io/python:3.12-debian13`, manifest `466580a4…`, exact local config `50ecc040…` | Exact local image; actual guarded scan-only execution refused it | 3 high + 56 medium matches, including DHI advisory for OpenSSL CVE-2026-72896; no inference |
| Red Hat `ubi9/python-312`, manifest `35488327…`, image config `15cf47ce…` | Direct immutable registry base screen after local Docker export ran out of space | 112 high + 1299 medium matches; no local exact-image qualification and no inference |

These are package/advisory match counts, not unique CVEs. The latter registry
screen is sufficient to reject the base but **cannot** substitute for a local
exact-image pass. `alternative-base-evidence.json` records the full digests,
counts and selected high advisory examples. No image pruning, weakened scan,
production action or third-party ONNX graph execution was performed. Public
third-party ONNX repackagings of the official SepFormer weights are not a
source-equivalent graph proof; author-supplied parity claims alone are not
independent qualification.

### SQLite-free signed-source feasibility screen

The latest stable [CPython 3.15.3 release](https://www.python.org/downloads/release/python-3153/) provides an official source SHA-256, Sigstore bundle and SPDX. The archive matched published `56662f9…`. The PSF-documented [Sigstore identity verification](https://www.python.org/downloads/metadata/sigstore/) for `hugo@python.org` and the GitHub OAuth issuer succeeded using the offline signed bundle. The online TUF refresh failed certificate verification; no TLS or signature check was disabled. The official SPDX was scanned without filtering under the same fresh Grype medium+ gate: 5 high and 8 medium package/advisory matches. **Five medium findings apply directly to CPython 3.15.3** (`CVE-2026-107784`, `CVE-2026-147483`, `CVE-2026-115559`, `CVE-2026-116566`, `CVE-2026-115791`), with scanner fix version 3.16.0. The additional bundled source components in that SPDX are not a claim that every component would be part of a final runtime. Even a source build that excludes `_sqlite3`, uses system Expat, and omits ensurepip cannot remove the interpreter findings by changing the optional SQLite configuration. A current upstream branch might contain backports, but it would need independently verified provenance, genuine package/SBOM identity, and a passing unmodified scan; changing or masking package version records would not qualify it.

The current Wolfi aarch64 package index shows `python-3.15-runtime` version `3.15.3_git20270101-r0` requiring `python-3.15-base` at that version, which in turn declares `so:libsqlite3.so.0`; the latest SQLite package remains 3.55.0-r0. Removing that library from the signed Python package would violate its dependency metadata. The official PyTorch CPU index contains Torch 2.16.0+cpu ARM64 cp315 and Torchaudio 2.11.1+cpu py3-none ARM64 wheels, but no ARM64 cp316 Torch wheel. 3.16 is not yet a stable release and the full 3.15 wheel closure would require a new independently audited lock; do not reuse cp312 wheels. Static inspection of the installed previously locked closure found FileLock's SQLite-specific read/write locks load lazily and handle missing SQLite, and Torch's Python-level `sqlite3` import in legacy nvprof parsing. This is encouraging but is not a full dependency or actual import test.

`cpython-source-evidence.json` records verified archive/bundle/SPDX and package index digests, scanner findings and the decision to stop before compilation or inference. No secure source-built runtime was constructed or qualified. The existing strict gate and user-facing worker hold remain unchanged.

### Exact-image evidence binding

The calibration evidence v2 now binds the reviewed separator source and
version file bytes from the scanned image, the complete exact installed
package version list, and checkout digests for the lock, Dockerfile, guard and
scorer. It rejects an unexpected entrypoint, root user, environment override,
duplicate packages or altered source. The scorer independently repeats the
strict exact separator-image Grype scan and installed closure/OSV audit in
addition to the existing native ASR scan and recomputes the output receipt.
It refuses stale/altered/legacy receipts or missing exact local separator
images before any separated-stream ASR. This does not prove model accuracy;
no actual separation was possible on any blocked base. Once a compatible
runtime qualifies, generate a fresh v2 receipt (old receipts are rejected).

## Pinned model provenance

Official [SpeechBrain model revision 21a5b500](https://huggingface.co/speechbrain/sepformer-whamr16k/tree/21a5b500c6f52fddc387c5d9e5fb13ffd6f039c5),
Apache-2.0 model card. Its authors report 13.5dB SI-SNRi on WHAMR simulated
mixtures, not meeting WER or ARM64 resource results. Only three inference
state checkpoints were downloaded and SHA-256 checked from official publisher
metadata; no optimizer, training set or remote code:

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| encoder.ckpt | 17,272 | 31d23d395a408b887b8f6ac01e477f00bcba27f95785426359fb52d52f1dc6ed |
| decoder.ckpt | 17,272 | 2d959cb46de5b15f008bf5476cf7c19bc680b310c7e10883e3eddfdbde533cb8 |
| masknet.ckpt | 113,112,646 | e5fb8c690668e5d1bbbc9a8256974577093a09cd08e845e9f30024fdd33472ce |

The [original training commit fc2eabb7](https://github.com/speechbrain/speechbrain/tree/fc2eabb7416b0ae68b3baaadb39972ea1d153985)
dual_path.py source hash was
`e6faa81da2c642024d3b348bab403eb0f03b3cff01cc0c5a4644cad983e51cc7`;
current official SpeechBrain 1.1.2 wheel class source matched the published
constructor architecture (hash
`fe2e358a2be8bbd3437027635315e0a9f429c34fa06dfcf341698e9fc59331a4`).
The runner uses reviewed fixed 16k/two-source hyperparameters, never executes
remote hyperpyyaml constructor tags, and strictly loads verified tensors
using `torch.load(...,weights_only=True)`, no allow-list bypass. Runtime
loading, class compatibility, actual separation, latency and peak RSS remain
unverified because the security preflight blocked execution.

`requirements.lock` is the complete hash-locked 39-package Linux ARM64
CPython 3.12 CPU-only closure: Torch 2.16.0+cpu, Torchaudio 2.11.1+cpu,
SpeechBrain 1.1.2, and binary transitive packages only. An exact public-package
OSV batch audit returned zero matches, install verified all package names and
versions (explicit CPU wheel local versions) and `pip check` passed. OSV
package audit is not a substitute for OS/container security validation.
The research image with those wheels was ~1.05GB; not a measured memory
bound for model inference.

## Reproduce after a vendor fix / compatible qualified base

Use a disposable ARM64 Linux host, not production. The source is the public
CC-BY 4.0 AMI calibration WAV `TS3003a-540-120.wav` produced by
`../native-ct2-asr/paired-meeting-quality.py`; verified SHA-256
`b46c2eef4d046495963588d435cd9601b862b2045102ec71cf5003e60e852851`.
No real user recording is accepted and held-out clips are not accepted by the
separator runner. See #97/overlap quality research for the AMI source and
attribution. Fetch only the three publisher checkpoint assets at the pinned
model revision given above, and only that public calibration clip.

The Dockerfile deliberately has **no default base**. Choose and independently
qualify a compatible official base; no production image, credentials, or
container volumes are mounted. For the cp312 lock the existing install method
was:

```sh
# In this experiment directory on a disposable host.
# The URL/hash-pinned lock excludes source builds and GPU packages.
uv pip install --target site --python-platform aarch64-manylinux_2_28 \
  --python-version 3.12 --only-binary :all: --require-hashes \
  --default-index https://pypi.org/simple -r requirements.lock
# Build network-disabled from the independently verified, compatible base.
docker build --platform linux/arm64 --network none --pull=false \
  --build-arg BASE=registry/name@sha256:<vendor-patched-arm64> \
  -t replaycue-sepformer:research .
# Confirm the exact config/image ID. Update the verified local Grype DB first.
SEP_ID=$(docker image inspect replaycue-sepformer:research --format '{{.Id}}')
python3 -B guarded_probe.py --image "$SEP_ID" \
  --scanner /path/to/checksum-verified/grype --scanner-sha256 <verified-binary-sha256> \
  --db-cache /path/to/fresh/grype-db --scan-only
# Only if the scan passes. Repeat preflight for the actual model probe.
python3 -B guarded_probe.py --image "$SEP_ID" \
  --scanner /path/to/checksum-verified/grype --scanner-sha256 <verified-binary-sha256> \
  --db-cache /path/to/fresh/grype-db --fixture /public/TS3003a-540-120.wav \
  --weights /public/verified-sepformer-weights
```

The guard requires a fresh valid DB (≤24h), exact ARM64 image ID, Grype
`--fail-on medium`, zero medium/high/critical matches, successful scan exit,
matching installed dependency closure and fresh exact public-package OSV
response. It invokes no model if any preflight fails. Probe/container execution
is nonroot, read-only, network-none, all capabilities dropped, no-new-privileges,
2GB memory+swap/2CPU/128 PIDs and bounded timeout. Only one exact public fixture and
three exact state checkpoint files mount read-only.

If the single fixed 3s probe has valid two-stream shape, measured memory below
2GB and estimated 79 windows + load ≤300s, rerun with
`--calibration-out /path/to/fresh/empty/public-output`. It repeats all guards,
runs only calibration using 3s windows/1.5s hop, local overlap waveform
permutation alignment and complementary crossfade. Anonymous output WAVs must
retain 1,920,000 samples (120s) and exact source time origin; no speaker
identity or embeddings. Record peak RSS, actual cgroup peak/limit, time,
permutation ambiguity/low correlation and original/stream SHA-256 values.
Actual full calibration still must fit the time and memory budgets.

Then, only after the verified full calibration separator evidence exists,
score separated streams with the unchanged native ASR candidate:

```sh
python3 -B score_calibration.py \
  --scanner /path/to/checksum-verified/grype --scanner-sha256 <verified-binary-sha256> \
  --db-cache /path/to/fresh/grype-db --fixture /public/TS3003a-540-120.wav \
  --assets /public/verified-native-model-and-vad \
  --annotations /public/ami-annotations.zip \
  --calibration-out /public/calibration-output
```

The scorer repeats the exact separator-image scan and closure/source audit and
verifies the exact #93 native ARM64 image with a new strict scan, pinned model/VAD hashes, current separation evidence, stream lengths/
digests, current wire and timestamp guards, and compares both raw and the
#97 conservative exact-acoustic-deduplicated views. It reports possible
near-time duplicates without deleting distinct acoustics. The pre-registered
calibration **research screen**, not a release threshold: at least 42/54
overlap reference words (two more than #93 calibration), WER ≤48/166,
nonoverlap matches ≥82/112, both streams complete, no unclear gaps/rejects,
and combined separation + ASR ≤300s under a 2GB per-process cap. If successful,
freeze exact model/runner/image provenance and then implement a separately
validated held-out test; no held-out execution in this handoff.
Do not claim speaker labels, app playback qualification, or release readiness.

## What was actually tested

- Publisher artifact hashes, source constructor parameters, official CPU
  wheels and complete package lock verified.
- Installed hash-locked 39 package closure and `pip check` passed; exact OSV
  zero advisories. Local Grype fresh strict OS gate failed as above.
- Guard's actual scan-only path refused the exact failed image before any
  model load.
- 39 local release-safeguard tests, 2 numeric-only synthetic stitch/
  permutation tests, and 3 existing meeting metric tests passed. No inference,
  separated speech, actual real-audio improvement, or production resource
  measurement occurred.

This is a reproducible blocked research handoff, not a candidate
replacement or a claim the overlap issue is fixed.
