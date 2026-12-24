# Native CTranslate2 feasibility only

The isolated #84 Python ASR image has a package dependency on SQLite via the
vendor Python standard library. This probe runs the unchanged native CTranslate2
4.9.4 and bundled OpenMP library from the hash-locked wheel instead of Python.
No vendor code is rebuilt, no installed APK metadata is deleted, and the strict
medium-or-higher gate remains unchanged. The source archive supplies only the
matching public C++ headers for the small application probe.

Run after building the existing ARM64 direct-CT2 experiment and fetching its
pinned public JFK fixture and English tiny model:

```sh
bash experiments/native-ct2-asr/test-native.sh replaycue-ct2-experiment /path/to/public-fixtures /path/to/verified/grype
```

The reference image verifies fixture and model hashes and creates one log-Mel
tensor. The native image runs generation and alignment on that same tensor and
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
