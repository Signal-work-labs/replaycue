# API and queue worker only. Native ASR is a separate network-isolated image.
FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS web-build

WORKDIR /web
COPY services/web/package.json services/web/package-lock.json* ./
RUN npm ci
COPY services/web/ ./
RUN npx tsc --noEmit && npx vite build --outDir /web/dist


# Ubuntu Noble has vendor patches for CVE-2026-151128 and CVE-2026-151129.
# Keep the vendor-patched glibc runtime for the locked application wheels.
FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09

RUN apt-get -o APT::Update::Error-Mode=any update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3.12 python3.12-venv ca-certificates libstdc++6 libgomp1 \
    && if dpkg-query -W perl-base >/dev/null 2>&1; then \
         dpkg --compare-versions "$(dpkg-query -W -f='${Version}' perl-base)" ge 5.38.2-3.2ubuntu0.9; \
       fi \
    && rm -rf /var/lib/apt/lists/*
RUN python3.12 -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

WORKDIR /app
COPY services/api/pyproject.toml services/api/requirements-app.txt services/api/requirements-build.txt ./
COPY services/api/src ./src
COPY --from=web-build /web/dist ./src/callsight/static
# Application-only runtime: no media/model dependencies. Keep the exact
# package inventory and lock; never install then hide a vulnerable package.
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements-build.txt -r requirements-app.txt \
    && pip install --no-cache-dir --no-index --no-build-isolation . \
    && pip check \
    && python -c 'import importlib.util as i; assert all(i.find_spec(m) is None for m in ("av","faster_whisper","ctranslate2","onnxruntime","tokenizers","numpy"))'

# Retain the former Debian image's UID/GID and mounted Whisper cache path.
# Some official Noble images allocate 1000 to ubuntu; only rename that known account.
RUN if getent passwd 1000 >/dev/null; then \
      test "$(id -un 1000)" = ubuntu && test "$(id -g ubuntu)" = 1000 \
      && usermod -l appuser -d /home/appuser -m ubuntu && groupmod -n appuser ubuntu; \
    else \
      groupadd -g 1000 appuser && useradd -u 1000 -g 1000 --create-home appuser; \
    fi \
    && test "$(id -u appuser)" = 1000 && test "$(id -g appuser)" = 1000 \
    && install -d -m 0755 -o appuser -g appuser /home/appuser /home/appuser/.cache
ENV HOME=/home/appuser
USER appuser

EXPOSE 8000
CMD ["uvicorn", "callsight.api:app", "--host", "0.0.0.0", "--port", "8000"]
