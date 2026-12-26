#!/usr/bin/env bash
# Feasibility only: no production inputs, network in the runtime, or application changes.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
donor="${1:?existing ARM64 direct-ct2 candidate required}"
assets="${2:?pinned public JFK fixture/model directory required}"
grype="${3:?verified Grype executable required}"
assets="$(cd "$assets" && pwd)"
ctx="$(mktemp -d)"
trap 'rm -rf "$ctx"' EXIT
cp "$src"/{Dockerfile,probe.cpp,fixture.py,runtime.lock,native-libs.sha256} "$ctx/"
curl -fLSs --retry 2 --max-time 90 https://codeload.github.com/OpenNMT/CTranslate2/tar.gz/b2dc7a95117021d02025914bc5d98c4692e385e5 -o "$ctx/ct2.tar.gz"
if command -v sha256sum >/dev/null; then
  (cd "$ctx"; echo 'a7364d7436d34888529bdf86b96e42443965815014eeab9c23461fa6b529ae63  ct2.tar.gz' | sha256sum -c -)
else
  (cd "$ctx"; echo 'a7364d7436d34888529bdf86b96e42443965815014eeab9c23461fa6b529ae63  ct2.tar.gz' | shasum -a 256 -c -)
fi
tar -xzf "$ctx/ct2.tar.gz" -C "$ctx"
# The reference process can write only synthetic outputs to this disposable directory.
mkdir "$ctx/out"
chmod 0777 "$ctx/out"
opts=(--rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges --memory 1g --cpus 2 --pids-limit 128 --tmpfs /tmp:rw,nosuid,nodev,noexec,size=128m)
docker run "${opts[@]}" -v "$ctx/fixture.py:/fixture.py:ro" -v "$ctx/out:/out" -v "$assets:/assets:ro" --entrypoint python "$donor" -c 'import sys;sys.path.insert(0,"/app");exec(open("/fixture.py").read())'
docker build --platform linux/arm64 --build-arg DONOR="$donor" -t replaycue-native-ct2:feasibility "$ctx"
read -r sot nts frames < "$ctx/out/args.txt"
docker run "${opts[@]}" -v "$ctx/out/features.f32:/features.f32:ro" -v "$assets/model:/model:ro" replaycue-native-ct2:feasibility /model /features.f32 "$sot" "$nts" "$frames" | awk '{$1=$1;print}' > "$ctx/out/actual.txt"
diff -u "$ctx/out/expected.txt" "$ctx/out/actual.txt"
echo "EXACT TOKEN AND ALIGNMENT PARITY"
docker run "${opts[@]}" --entrypoint /bin/sh replaycue-native-ct2:feasibility -ec '
  /lib/ld-linux-aarch64.so.1 --list /usr/local/bin/native-probe
  ! command -v python && ! command -v python3 && ! apk info -e sqlite-libs
' > "$ctx/links.txt"
if grep -Ei 'libsqlite|libpython|libav(codec|format|util|filter|device)|libsw(resample|scale)|ffmpeg|not found' "$ctx/links.txt"; then exit 1; fi
# Truncated feature tensor must be rejected, not decoded.
: > "$ctx/out/empty.f32"
if docker run "${opts[@]}" -v "$ctx/out/empty.f32:/features.f32:ro" -v "$assets/model:/model:ro" replaycue-native-ct2:feasibility /model /features.f32 "$sot" "$nts" "$frames"; then
  echo 'invalid input accepted'; exit 1
fi
docker image inspect replaycue-native-ct2:feasibility --format '{{.Id}} {{.Architecture}} {{.Size}}'
"$grype" docker:replaycue-native-ct2:feasibility --fail-on medium
