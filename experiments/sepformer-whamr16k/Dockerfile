# No default base: choose an independently qualified official ARM64 CPython
# 3.12 image, then guarded_probe.py verifies the exact result before execution.
ARG BASE
FROM ${BASE}
COPY site /opt/sep/site
COPY separator.py /opt/sep/separator.py
COPY versions.json /opt/sep/versions.json
ENV PYTHONPATH=/opt/sep/site PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 HOME=/tmp
RUN python -B -c 'import importlib.metadata as md,json,re; x={re.sub(r"[-_.]+","-",d.metadata["Name"].lower()):d.version for d in md.distributions(path=["/opt/sep/site"])}; e=json.load(open("/opt/sep/versions.json")); assert set(x)==set(e);assert all(x[k].split("+")[0]==v for k,v in e.items()); assert x["torch"]=="2.16.0+cpu" and x["torchaudio"]=="2.11.1+cpu"; print("Verified installed closure",len(x))' && python -m pip check
USER 65532:65532
ENTRYPOINT ["python","-B","/opt/sep/separator.py"]
