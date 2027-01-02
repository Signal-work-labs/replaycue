# Native CTranslate2 feasibility only

The isolated #84 Python ASR image has a package dependency on SQLite via the
vendor Python standard library. This probe runs the unchanged native CTranslate2
4.9.4 and bundled OpenMP library from the hash-locked wheel instead of Python.
No vendor code is rebuilt, no installed APK metadata is deleted, and the strict
medium-or-higher gate remains unchanged. The source archive supplies only the
matching public C++ headers for the small application probe.

Run after building the existing ARM64 direct-CT2 experiment and fetching its
pinned public JFK fixture and English tiny model. The probe now extends the
exact native pipeline image, sharing its signed BusyBox-free package closure
instead of maintaining a second, vulnerable Wolfi base:

```sh
bash experiments/native-ct2-asr/build-pipeline.sh replaycue-ct2-experiment
bash experiments/native-ct2-asr/test-native.sh replaycue-ct2-experiment /path/to/public-fixtures /path/to/verified/grype replaycue-native-pipeline:local
```

The reference image verifies fixture and model hashes and creates one log-Mel
tensor. The test verifies the probe image's layer ancestry against the exact local
pipeline image, then runs and scans the probe by immutable image ID.
The native image runs generation and alignment on that same tensor and
must match every token ID and alignment frame exactly. The image must preserve
the installed APK closure and vendor binary hashes, reject malformed tensors,
lack Python, SQLite and FFmpeg linkage, and pass the strict Grype gate. Continue
running the existing exact-dependency/native advisory audit as well; image scans
are not comprehensive evidence about embedded libraries.

**Not a replacement ASR service:** the native probe does not decode audio,
compute features, run Silero VAD, tokenize/group UTF-8, process chunk overlaps,
accept requests, identify speakers or perform multilingual qualification. It has
no service endpoints and is not a deployment candidate. Port and validate these
components, full recording bounds, and the private socket protocol before any
promotion. Leave the existing gates and production configuration intact.

## Full native sidecar candidate

The separate native build now replaces NumPy DSP with bounded C++ resampling and
400-point FFT/log-Mel extraction, Silero VAD with the unchanged vendor ONNX
Runtime 1.32.0 C++ library, and Python tokenization with verified Whisper
byte-level vocabulary decoding plus utf8proc Unicode handling. The existing
locked Symphonia decoder remains the only media parser. All vendor shared
libraries and header inputs are hash-verified, Wolfi's complete package closure
is pinned and kept intact, and the header-only JSON dependency's build SBOM is
preserved. The native source identities are included in the exact OSV audit.
There is no Python interpreter, SQLite or FFmpeg in the native candidate.

```sh
bash experiments/native-ct2-asr/build-pipeline.sh replaycue-ct2-experiment
bash scripts/test-isolated-asr.sh replaycue-native-pipeline:local replaycue-app-only-experiment /path/to/public-fixtures replaycue-ct2-experiment
grype docker:replaycue-native-pipeline:local --fail-on medium
```

The native sidecar implements the existing private framed Unix socket and
version-1 JSON contract (64 MiB encoded / 600 seconds / 120 MiB decoded PCM /
16 MiB reply / 100,000 words, 60-second upload and 30-second reply deadlines,
180-second decoder deadline). The test exercises actual worker processing and
rule analysis with mocked database/object-store persistence, signed-out HTTP,
invalid media, silence, nearly duplicate stereo, malformed wire requests,
the pinned 110s speech and 600s stereo silence. The reference comparison allows
a small explicit numerical tolerance: at least 98% exact word-position matches
and no timestamp delta larger than 300 ms on the one pinned recording. It is
not a WER or a quality guarantee.

The default pinned English tiny model is the tested socket profile. Optional
native CLI/socket flags `multilingual-tiny` or `multilingual-small` and `en`,
`hi` or `auto` enable the previously pinned multilingual models. Automatic
language selection rejects unsupported/uncertain clips. Those profiles are
research only. No language beyond English/Hindi is qualified, mono diarization
is still unavailable, and small-model performance/quality, real long-call
accuracy and release rollback must be evaluated. Keep models mounted read-only
and the runtime network-disabled, nonroot, with the dedicated private socket
directory. Do not publish or promote this runtime as a production replacement
until model and workflow parity with the current provider is verified.
The dedicated **Native ASR candidate (not a release)** CI workflow tests the
native profile separately. The original **arm64-offline-inference** check now
runs the same native replacement service against the app and real Postgres
queue; it retains its strict medium+ scan for the exact runnable inference
image, as well as the app's high+ scan. The pinned Python image is used solely
as a disposable reference for comparison and as a donor of hash-verified
vendor binaries. Its unpatched SQLite dependency is a known build/reference
environment risk; it is never the candidate service or shipped in the native
image. No SQLite data migration is necessary: all application persistence
already uses Postgres (including job claims, reports and transcript records).
The inference service is deliberately stateless and network-disabled.
The required Docker release-candidate check now builds the canonical app-only
image plus native service, and retains both strict gates. The running legacy
production FFmpeg image is unchanged until provider parity and rollout are
qualified. Do not merge or deploy this draft.

### Local qualification evidence (2026-12-24)

Exact ARM64 candidate image `sha256:97d97daf01382335e580e7d109dd177e43fec61166b776a03d5e04c7d5c3a092`
(57,299,156 bytes) passed the strict medium+ Grype scan with no findings,
and all 60 locked dependency/native source OSV queries returned no advisory
matches. The app-only image retains its independent high/critical gate.
All seven local synthetic audio/video format fixtures and the actual
110-second public speech queue-worker integration passed. On the pinned
speech recording, the native implementation matched 329/332 reference words
exactly (one lexical difference and two punctuation/case differences),
with max timestamp delta 0.220s. The native sidecar rejected malformed
frames, invalid media and ambiguous duplicate stereo; 600s stereo silence
returned no speech in ~2.6s. Container peak on that English integration
run was 369,885,184 bytes under the 1 GiB cap.

The forced-Hindi native small profile accepted all five immutable public
clips from the existing multilingual evaluation (31 edits / 47 reference
words, WER 66.0%; Python direct-small 32/47, legacy faster-whisper small
30/47). This is poor absolute accuracy, despite being comparable to the
reference on this tiny set. Small-model container memory peak was
981,037,056 bytes using a disposable 2 GiB research cap; keep it out of
the default sidecar profile until separately qualified. No customer
recordings were used. Do not treat this evidence as production clearance.

Native small auto-language selection accepted only 2/5 Hindi clips and
rejected the other three (two uncertain, one unsupported). The multilingual
tiny profile loaded and transcribed one pinned Hindi clip; this is merely a
smoke test, not quality evidence. The auto/tiny evaluation container reached
1,092,886,528 bytes under a 2 GiB research cap, above the default 1 GiB
English budget. Keep automatic/multilingual modes unpromoted.

To reproduce the local optional language smoke after acquiring the pinned
fixtures/models documented in the direct-CT2 experiment, verify the fixture
hashes in `multilingual_eval.py`, then mount only those public assets:

```sh
docker run --rm --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --memory 2g --cpus 2 --pids-limit 128 \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=256m \
  --mount "type=bind,src=$ASSETS,dst=/fixtures,readonly" \
  replaycue-native-pipeline:local /usr/local/bin/native-asr \
  --source /fixtures/hi-801.mp3 /fixtures/small /fixtures/vad.onnx \
  multilingual-small hi
```

Use `auto` instead of `hi` for detection. The model verifier compares
the immutable SHA-256 of all four model files and the VAD before loading.

### RCASR004 anonymous speaker separation (qualification only)

The separately built V4 image derives from the exact V3 native image, adds the
pinned Sherpa-ONNX 2.0.4 C API and its separate ONNX Runtime library, and runs
speaker segmentation and WeSpeaker embeddings out of process. It does not
replace the production Compose command. The helper uses 120-second core
windows with 8 seconds of context; it reads only bounded normalized PCM,
retains at most 16 in-recording speaker vectors, and never persists or returns
embeddings. Ambiguous global matches and overlapping/uncovered word evidence
are labeled Unknown speaker rather than guessed. Explicit distinct stereo
channels retain their channel identities. A V4 client requires response
version 2; V1–V3 remain unchanged.

The controlled public recording verifies repeated voices across 12-second
windows and the real V4 worker test exercises alternating voices across a
120-second boundary, with an actual upload, Postgres/MinIO, report and playback.
The strict medium-or-higher scan on the derivative remains mandatory. These
tests are not a representative diarization error rate, overlap transcription
benchmark, long continuous speech benchmark, or complete embedded dependency
SBOM. The image remains research-only until those and deployment, language
quality, reproducible vendor-component provenance and resource limits qualify.

Hindi screening uses the official Collabora CC BY 4.0 CTranslate2 conversion
`collabora/faster-whisper-small-hindi` at
`92e09a8982af971cf2033ed592d4ef8b249baad2`; all five data artifacts are SHA-256
pinned. The explicit `hindi-small` mode requires `hi`, never automatically
routes English or multilingual calls to a Hindi specialist. The small screening
compares nine fixed FLEURS public Hindi read-speech clips with native small on
the same forced language, image memory cap and word alignment; rejection is
failure, and improvement must be at least 20% relative with WER at most 30%.
This is not a qualified production language profile or Hinglish benchmark.

The pinned conversion has an empty model-default suppression list; despite a
no-timestamps prompt, the diagnostic on the first pinned FLEURS clip emitted
one terminal timestamp (9.12 s). Some longer clips also emitted identical
adjacent end/start timestamps between nonempty text spans. Suppressing every
control during generation caused max-length output and an invalid Unicode
boundary, so do not use that workaround. Only this pinned profile may parse
the observed grammar: strictly increasing, bounded timestamps, exactly equal
interior pairs separating nonempty text spans, and a terminal timestamp.
Unknown, lone, duplicated/reversed or unclosed controls are rejected. All text
tokens are retained, and word alignment remains independent and must agree
with the terminal boundary. Unit tests exercise valid and invalid boundaries
at native build time. The nine-clip screening criteria do
not change and do not establish release readiness.
