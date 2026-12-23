FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS web-build

WORKDIR /web
COPY services/web/package.json services/web/package-lock.json* ./
RUN npm ci
COPY services/web/ ./
RUN npx tsc --noEmit && npx vite build --outDir /web/dist


FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

WORKDIR /app
COPY services/api/pyproject.toml services/api/requirements-asr.txt services/api/requirements-build.txt ./
COPY services/api/src ./src
COPY --from=web-build /web/dist ./src/callsight/static
# Add diarize for speaker separation in mono recordings (CPU PyTorch):
#   docker compose build --build-arg EXTRAS=asr,diarize
ARG EXTRAS=asr
# PyPI's torch bundles ~4 GB of CUDA libraries; the worker runs on CPU, so add the CPU index
# (its +cpu builds win on version). Resolved in one pass: preinstalling torch made pip backtrack.
RUN case "${EXTRAS}" in \
      asr) pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements-build.txt -r requirements-asr.txt \
           && pip install --no-cache-dir --no-index --no-build-isolation ".[asr]" && pip check ;; \
      *diarize*) pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu ".[${EXTRAS}]" ;; \
      *) pip install --no-cache-dir ".[${EXTRAS}]" ;; \
    esac

RUN useradd --create-home appuser
USER appuser
# Whisper models download here on first use; compose mounts a volume so they persist.
RUN mkdir -p /home/appuser/.cache

EXPOSE 8000
CMD ["uvicorn", "callsight.api:app", "--host", "0.0.0.0", "--port", "8000"]
