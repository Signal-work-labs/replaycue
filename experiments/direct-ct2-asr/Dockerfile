# Experiment image only; build from a disposable context with the compiled decoder.
FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09
RUN apt-get -o APT::Update::Error-Mode=any update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3.12 python3.12-venv ca-certificates libstdc++6 libgomp1 \
    && if dpkg-query -W perl-base >/dev/null 2>&1; then dpkg --compare-versions "$(dpkg-query -W -f='${Version}' perl-base)" ge 5.38.2-3.2ubuntu0.9; fi \
    && rm -rf /var/lib/apt/lists/*
RUN python3.12 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH HOME=/tmp PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt requirements-build.txt ./
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements-build.txt -r requirements.txt \
    && pip check \
    && python -c 'import importlib.util as i; assert i.find_spec("av") is None and i.find_spec("faster_whisper") is None'
COPY direct.py test_direct.py test_decoder.py ./
COPY decoder /usr/local/bin/replaycue-audio-decode
USER 65532:65532
CMD ["python", "-m", "unittest", "discover", "-v"]
