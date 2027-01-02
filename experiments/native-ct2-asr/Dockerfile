# Reuse the full, signed and locked native pipeline package root. The
# disposable probe adds only its executable and verifies the same closure.
ARG PIPELINE=replaycue-native-pipeline:local
FROM ${PIPELINE} AS pipeline
FROM cgr.dev/chainguard/wolfi-base@sha256:25de3aff4a3a36db9cf0e52d596d07240e7b50a2ea62c33b2f85af00ef34ef48 AS build
RUN apk add --no-cache libgcc=16.2.0-r5 libstdc++=16.2.0-r5 utf8proc=2.12.0-r1
RUN apk add --no-cache build-base=1-r11 utf8proc-dev=2.12.0-r1 nlohmann-json-dev=3.12.0-r6
COPY --from=pipeline /opt/ct2/lib /opt/ct2/lib
COPY CTranslate2-b2dc7a95117021d02025914bc5d98c4692e385e5/include /include
COPY probe.cpp /probe.cpp
RUN g++ -std=c++17 -O2 -I/include /probe.cpp -L/opt/ct2/lib -l:libctranslate2-4090c781.so.4.9.4 -Wl,-rpath,/opt/ct2/lib -Wl,-rpath-link,/opt/ct2/lib -o /native-probe
FROM pipeline AS candidate
COPY --from=build /native-probe /usr/local/bin/native-probe
COPY pipeline-runtime.lock /opt/ct2/probe-runtime.lock
COPY native-libs.sha256 /opt/ct2/
RUN set -e; set -o pipefail; cd /opt/ct2/lib; sha256sum -c ../native-libs.sha256; \
    test "$(cat ../probe-runtime.lock)" = "$(cat ../pipeline-runtime.lock)"; \
    actual="$(while IFS= read -r row; do case "$row" in P:*) package="${row#P:}";; V:*) printf '%s=%s\n' "$package" "${row#V:}";; esac; done < /lib/apk/db/installed | LC_ALL=C sort)"; \
    if [ "$actual" != "$(cat ../probe-runtime.lock)" ]; then exit 1; fi; \
    if [ -e /bin/busybox ] || command -v python || command -v python3 || apk info -e sqlite-libs || apk info -e busybox; then exit 1; fi
USER 65532:65532
ENTRYPOINT ["/usr/local/bin/native-probe"]
