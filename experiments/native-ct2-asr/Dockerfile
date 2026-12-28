ARG DONOR=replaycue-ct2-experiment
FROM ${DONOR} AS donor
FROM cgr.dev/chainguard/wolfi-base@sha256:25de3aff4a3a36db9cf0e52d596d07240e7b50a2ea62c33b2f85af00ef34ef48 AS runtime
RUN apk add --no-cache libgcc=16.2.0-r5 libstdc++=16.2.0-r5
FROM runtime AS build
RUN apk add --no-cache build-base
COPY --from=donor /opt/venv/lib/python3.14/site-packages/ctranslate2.libs /opt/ct2/lib
COPY CTranslate2-b2dc7a95117021d02025914bc5d98c4692e385e5/include /include
COPY probe.cpp /probe.cpp
RUN g++ -std=c++17 -O2 -I/include /probe.cpp -L/opt/ct2/lib -l:libctranslate2-4090c781.so.4.9.4 -Wl,-rpath,/opt/ct2/lib -Wl,-rpath-link,/opt/ct2/lib -o /native-probe
FROM runtime AS candidate
COPY --from=donor /opt/venv/lib/python3.14/site-packages/ctranslate2.libs /opt/ct2/lib
COPY --from=donor /opt/venv/lib/python3.14/site-packages/ctranslate2-4.9.4.dist-info /opt/ct2/ctranslate2-4.9.4.dist-info
COPY --from=build /native-probe /usr/local/bin/native-probe
COPY runtime.lock native-libs.sha256 /opt/ct2/
RUN cd /opt/ct2/lib && sha256sum -c ../native-libs.sha256 \
    && awk -F: '/^P:/{p=$2}/^V:/{print p"="$2}' /lib/apk/db/installed | sort > /tmp/package-closure \
    && cmp /tmp/package-closure /opt/ct2/runtime.lock && rm /tmp/package-closure \
    && ! command -v python && ! command -v python3 && ! apk info -e sqlite-libs
USER 65532:65532
ENTRYPOINT ["/usr/local/bin/native-probe"]
