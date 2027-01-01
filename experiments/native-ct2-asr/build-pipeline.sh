#!/usr/bin/env bash
# Experimental native English sidecar; no production changes.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
donor="${1:?hash-locked ARM64 direct CTranslate2 reference image required}"
revision="$(git -C "$src" rev-parse HEAD)"
ctx="$(mktemp -d)"
trap 'rm -rf "$ctx"' EXIT
cp "$src"/{Dockerfile.pipeline,native.cpp,engine.hpp,hindi-terminal.hpp,hindi-terminal-test.cpp,meeting-context.hpp,meeting-context-test.cpp,pipeline-runtime.lock,pipeline-libs.sha256,onnx-headers.sha256} "$ctx/"
cd "$ctx"
curl -fLSs --retry 2 --max-time 90 https://codeload.github.com/OpenNMT/CTranslate2/tar.gz/b2dc7a95117021d02025914bc5d98c4692e385e5 -o ct2.tar.gz
echo 'a7364d7436d34888529bdf86b96e42443965815014eeab9c23461fa6b529ae63  ct2.tar.gz' > source.sha256
while read -r digest name; do
  curl -fLSs --retry 2 --max-time 90 "https://raw.githubusercontent.com/microsoft/onnxruntime/fab30a46491a40f5e4c968b80e8a59acbbb91b53/include/onnxruntime/core/session/$name" -o "$name"
done < onnx-headers.sha256
if command -v sha256sum >/dev/null; then
  sha256sum -c source.sha256; sha256sum -c onnx-headers.sha256
else
  shasum -a 256 -c source.sha256; shasum -a 256 -c onnx-headers.sha256
fi
tar -xzf ct2.tar.gz
docker build --platform linux/arm64 --label "org.opencontainers.image.revision=$revision" --build-arg DONOR="$donor" -f Dockerfile.pipeline --tag replaycue-native-pipeline:local .
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges replaycue-native-pipeline:local sh -ec '
  /lib/ld-linux-aarch64.so.1 --list /usr/local/bin/native-asr
  /lib/ld-linux-aarch64.so.1 --list /usr/local/bin/replaycue-audio-decode
  if [ ! -x /usr/bin/sha256sum ] || [ -e /bin/busybox ]; then exit 1; fi
  if command -v python || command -v python3 || apk info -e sqlite-libs || apk info -e busybox; then exit 1; fi
' > links.txt
if grep -Ei 'libsqlite|libpython|libav(codec|format|util|filter|device)|libsw(resample|scale)|ffmpeg|not found' links.txt; then exit 1; fi
docker image inspect replaycue-native-pipeline:local --format '{{.Id}} {{.Architecture}} {{.Size}}'
