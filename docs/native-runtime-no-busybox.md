# Native runtime without BusyBox (qualification candidate, not a release)

The #98 exact ARM64 CI (`53157039135`, job `164608934007`) completed the
native protocol tests and app high+ scan, but the native medium+ scan failed
on Wolfi BusyBox `1.38.0-r4`, CVE-2026-157324 (high) and CVE-2026-157325
(medium). The official Wolfi ARM64 repository did not expose a patched
BusyBox version on 1 January 2027. This candidate does not use an ignore,
severity override, unverified patch, or scanner metadata suppression.

The compilation stage remains pinned; the shipped ARM64 filesystem is built
separately from signed packages in `pipeline-runtime.lock`, retaining the
complete APK installed database and SBOMs. The exact 32-package closure is
compared in the package assembly stage and again in the final image. GNU
bash-binsh, coreutils and grep provide the existing shell, digest, startup,
and diagnostic functions. No BusyBox package/binary is installed in the
runtime; Python, SQLite and FFmpeg remain excluded. The existing C++ digest
validation verifies the same bounded immutable file hashes using the absolute
GNU sha256sum path. The Unix-socket readiness check still requires the same
AF_UNIX listener flags, type, state and exact pathname. No confidence,
model, partial-transcript, language, native protocol, speaker attribution,
security or release authorization criterion changes.

## Local diagnostic evidence

* On 1 January, the exact new package builder target assembled all 32 signed
  packages, compared the lock and verified the runtime utilities. No package
  metadata was deleted. A locally rebuilt INT8 native diagnostic used this
  actual package root and the previously verified native library and decoder
  donor, with the source files of this branch (only digest tool path changed).
  Its exact ARM64 image ID was
  `sha256:0692c4948f398c6e6d4a88436c5f3599ccca748c473a495bc8081f499104080f`.
  All four locked CTranslate2/ONNX Runtime library hashes, both dynamic
  loader closures, absent BusyBox/Python/SQLite and the final package lock
  were checked. The exact diagnostic image passed Grype v0.124.0 with valid
  database built `2027-01-01T06:21:09Z`, update check required, database age
  validated, `ignore: []`, medium threshold: **zero findings and zero ignored
  matches**. It is not the canonical CI-built release image.
* 15 existing release safeguards, 3 coverage tests, and 44 existing C++
  context/grammar checks passed. Shell syntax and diff checks passed.
* The previous paired-meeting diagnostic was reused on the same pinned public
  AMI clips and model with no private data or network-enabled inference.
  Calibration TS3003a, 120s: 28.92% chronological WER and 74.07% overlapping-word
  recall, unchanged from #97's exact prior native diagnostic. IS1009b high-overlap
  window, 120s: 30.29% WER, 48.16% overlap recall, 89.77% nonoverlap recall,
  also identical to the prior native diagnostic. TS3003b no-overlap: 20.14%
  WER and 80.92% word recall; ES2004b natural: 20.70% WER and 81.82% overlap
  recall. Three held-out windows (1087 reference words, 267 overlapped):
  25.39% chronological WER, 50.94% overlap recall, 84.15% nonoverlap recall,
  all equal to the prior #97 single-stream candidate. All four valid complete
  responses, no rejected or unclear intervals. This is diagnostic evidence
  only, not proof of sufficient meeting or overlapping-speech quality.

The exact CI-built app/native image pair still needs all of the original
workflow, security, actual upload/worker/playback, long recording, rollback,
representative fixed-English meeting and overlap qualification evidence. Keep
this draft and #93 held. Never merge or restart the paused production worker
on the basis of this local result alone.
