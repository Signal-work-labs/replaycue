#!/usr/bin/env python3
"""Fail-closed local research preflight + public calibration probe.

No production data, no release receipt, no tag-based image execution.
The Grype scan is local; OSV receives only the pinned public dependency names.
Any missing/stale/failed audit prevents model execution.
"""
import argparse
import collections
from datetime import datetime, timezone, timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import wave
import urllib.request

HERE=Path(__file__).resolve().parent
MEMORY=2*1024**3
IMAGE=re.compile(r"sha256:[a-f0-9]{64}")
HASH=re.compile(r"[a-f0-9]{64}")
FIXTURE="TS3003a-540-120.wav"
FIXTURE_SHA="b46c2eef4d046495963588d435cd9601b862b2045102ec71cf5003e60e852851"
WEIGHTS={
 "encoder.ckpt":"31d23d395a408b887b8f6ac01e477f00bcba27f95785426359fb52d52f1dc6ed",
 "decoder.ckpt":"2d959cb46de5b15f008bf5476cf7c19bc680b310c7e10883e3eddfdbde533cb8",
 "masknet.ckpt":"e5fb8c690668e5d1bbbc9a8256974577093a09cd08e845e9f30024fdd33472ce",
}
MODEL=hashlib.sha256(json.dumps(WEIGHTS,sort_keys=True,separators=(",",":")).encode()).hexdigest()
EVIDENCE_SCHEMA="replaycue-sepformer-calibration-v2"
IMAGE_FILES={"separator.py":"/opt/sep/separator.py","versions.json":"/opt/sep/versions.json"}


def require(condition,message):
 if not condition:raise ValueError(message)


def sha(path):
 with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def verify(path,digest):
 require(type(digest) is str and HASH.fullmatch(digest) and path.is_file() and sha(path)==digest,
         "artifact digest mismatch")


def validate_scan(report,image,now=None):
 """Accept only a fresh Grype local report for the exact ARM64 image."""
 require(type(report) is dict and type(report.get("matches")) is list,"invalid scan report")
 descriptor=report.get("descriptor",{})
 require(descriptor.get("name")=="grype","unexpected scanner")
 config=descriptor.get("configuration",{})
 require(config.get("fail-on-severity")=="medium" and config.get("only-fixed") is False
         and config.get("only-notfixed") is False and config.get("ignore-wontfix") in (False,"")
         and config.get("exclude")==[] and config.get("vex-documents")==[],"unexpected filtering or scan severity")
 status=descriptor.get("db",{}).get("status",{})
 require(status.get("valid") is True,"invalid vulnerability database")
 built=datetime.fromisoformat(status["built"].replace("Z","+00:00"))
 now=now or datetime.now(timezone.utc)
 require(timedelta(minutes=-5)<=now-built<=timedelta(hours=24),"vulnerability database stale or future")
 source=report.get("source",{});target=source.get("target",{})
 require(source.get("type")=="image" and target.get("imageID")==image
       and target.get("architecture")=="arm64" and target.get("os")=="linux",
       "scan image ID/architecture mismatch")
 severities=collections.Counter()
 for m in report["matches"]:
  s=m.get("vulnerability",{}).get("severity")
  require(s in ("Negligible","Low","Medium","High","Critical","Unknown"),"invalid vulnerability severity")
  severities[s]+=1
 require(not any(severities[s] for s in ("Medium","High","Critical")),
         "medium/high/critical advisory gate failed: "+str(dict(severities)))
 return {"image":image,"grype_version":descriptor.get("version"),"db_built":status["built"],
         "severity_counts":dict(severities)}


def scan(image,scanner,scanner_sha,db):
 require(IMAGE.fullmatch(image),"require exact local image id")
 verify(scanner,scanner_sha)
 check=subprocess.run(["docker","image","inspect",image,"--format","{{.Id}} {{.Architecture}}"],
                      check=True,capture_output=True,text=True,timeout=30).stdout.strip()
 require(check==image+" arm64","image identity mismatch")
 env={k:os.environ[k]for k in ("PATH","HOME","DOCKER_HOST","DOCKER_CONTEXT")if k in os.environ}
 env.update(GRYPE_DB_CACHE_DIR=str(db.resolve()),GRYPE_DB_AUTO_UPDATE="false",GRYPE_CHECK_FOR_APP_UPDATE="false")
 # Explicit empty user config; retain only the official scanner defaults.
 # Avoid inheriting a dotfile containing user/package advisory excludes.
 with tempfile.TemporaryDirectory(prefix="sepformer-grype-config-") as tmp:
  cfg=Path(tmp)/"grype.yaml";cfg.write_text("ignore: []\nexclude: []\nonly-fixed: false\nonly-notfixed: false\nvex-documents: []\n")
  result=subprocess.run([str(scanner.resolve()),"--config",str(cfg),"docker:"+image,"--fail-on","medium","-o","json"],
       capture_output=True,text=True,timeout=180,env=env)
 # Never accept a nonzero scanner return even if the output looks benign.
 report=json.loads(result.stdout)
 summary=validate_scan(report,image)
 require(result.returncode==0,"scanner did not return success")
 return summary


def validate_osv(versions,response):
 require(type(response) is dict and type(response.get("results")) is list
         and len(response["results"])==len(versions),"incomplete OSV response")
 bad=[]
 for pkg,item in zip(versions,response["results"]):
  require(type(item) is dict and type(item.get("vulns",[])) is list,"invalid OSV result")
  if item.get("vulns"):bad.append(pkg)
 require(not bad,"Python advisory gate failed: "+", ".join(bad))
 return {"public_packages_audited":len(versions),"advisory_matches":0}


def source_manifest():
 return {name:sha(HERE/name) for name in (*IMAGE_FILES,"requirements.lock","Dockerfile","guarded_probe.py","score_calibration.py")}


def validate_image_config(config):
 require(type(config) is dict and config.get("Entrypoint")==["python","-B","/opt/sep/separator.py"]
         and config.get("User")=="65532:65532" and config.get("Cmd") in (None,[]),
         "unexpected separator image entrypoint/user")
 expected={"PYTHONPATH":"/opt/sep/site","PYTHONNOUSERSITE":"1","PYTHONDONTWRITEBYTECODE":"1",
           "HF_HUB_OFFLINE":"1","HF_DATASETS_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1","HOME":"/tmp",
           "OMP_NUM_THREADS":"2","MKL_NUM_THREADS":"2","OPENBLAS_NUM_THREADS":"2"}
 raw=config.get("Env")
 require(type(raw) is list and all(type(x) is str and "=" in x for x in raw),"invalid image environment")
 env=dict(x.split("=",1) for x in raw)
 require(len(env)==len(raw) and all(env.get(k)==v for k,v in expected.items())
         and not any(k in env for k in ("PYTHONHOME","LD_PRELOAD","PYTHONSTARTUP")),"unexpected separator environment")


def validate_installed(versions,report):
 require(type(report) is dict and set(report)=={"packages","file_sha256"},"invalid installed audit")
 rows=report["packages"]
 require(type(rows) is list and all(type(x) is list and len(x)==2 and all(type(y) is str for y in x) for x in rows),
         "invalid installed distribution metadata")
 actual=dict(rows)
 require(len(rows)==len(actual) and set(actual)==set(versions) and all(actual[k]==v+("+cpu" if k in ("torch","torchaudio") else "") for k,v in versions.items())
      and actual["torch"]=="2.16.0+cpu" and actual["torchaudio"]=="2.11.1+cpu","installed Python closure mismatch")
 manifest=source_manifest()
 require(report["file_sha256"]=={k:manifest[k] for k in IMAGE_FILES},"separator image code/config bytes do not match reviewed checkout")
 return manifest


def audit_python(image):
 versions=json.loads((HERE/"versions.json").read_text())
 cfg=subprocess.run(["docker","image","inspect",image,"--format","{{json .Config}}"],
                    check=True,capture_output=True,text=True,timeout=30).stdout
 validate_image_config(json.loads(cfg))
 # Run isolated interpreter only after exact image scan. Inspect metadata and
 # file bytes without importing any separator/model code or loading checkpoints.
 code=('import hashlib,importlib.metadata as md,json,re;from pathlib import Path; '
       'files='+repr(IMAGE_FILES)+'; '
       'print(json.dumps({"packages":[[re.sub(r"[-_.]+","-",d.metadata["Name"].lower()),d.version] for d in md.distributions(path=["/opt/sep/site"])],'
       '"file_sha256":{k:hashlib.sha256(Path(v).read_bytes()).hexdigest() for k,v in files.items()}}))')
 base=["docker","run","--rm","--pull","never","--network","none","--read-only","--user","65532:65532",
       "--cap-drop","ALL","--security-opt","no-new-privileges","--memory","256m","--memory-swap","256m","--cpus","1",
       "--pids-limit","64","--entrypoint","python",image]
 result=subprocess.run(base+["-I","-B","-c",code],check=True,capture_output=True,text=True,timeout=30)
 require(len(result.stdout.encode())<=65536,"oversized installed audit")
 manifest=validate_installed(versions,json.loads(result.stdout))
 body={"queries":[{"package":{"name":k,"ecosystem":"PyPI"},"version":v} for k,v in versions.items()]}
 req=urllib.request.Request("https://api.osv.dev/v1/querybatch",data=json.dumps(body).encode(),
                             headers={"Content-Type":"application/json"},method="POST")
 with urllib.request.urlopen(req,timeout=45) as r:
  raw=r.read(2_000_001)
 require(len(raw)<=2_000_000,"oversized advisory response")
 return {**validate_osv(versions,json.loads(raw)),"source_manifest_sha256":manifest}


def validate_probe(header,report):
 require(header.get("model_manifest_sha256")==MODEL and header.get("release_qualified") is False
          and header.get("source_sha256")==FIXTURE_SHA,"probe provenance")
 require(report.get("release_qualified") is False and report.get("output_shape")==[2,48000],"invalid probe shape")
 elapsed=report.get("probe_inference_seconds")
 require(isinstance(elapsed,(int,float)) and not isinstance(elapsed,bool) and math.isfinite(elapsed) and elapsed>0,
         "invalid probe elapsed time")
 for name in ("process_peak_rss_bytes","cgroup_memory_peak_bytes"):
  x=report.get(name);require(type(x) is int and 0<x<=MEMORY,"probe exceeded or omitted memory budget")
 require(report.get("cgroup_memory_limit_bytes")==MEMORY,"expected hard memory cap missing")
 rms=report.get("rms_streams");require(type(rms) is list and len(rms)==2 and all(type(x) in (float,int)
       and math.isfinite(x) and x>=0 for x in rms),"invalid stream amplitudes")
 load=header.get("model_load_s");require(type(load) in (int,float)and math.isfinite(load)and load>=0,"invalid model load time")
 return {"estimated_79_window_seconds":round(79*elapsed+load,2),
         "probe_model_load_s":load,"probe_inference_s":elapsed,
         "process_peak_rss_bytes":report["process_peak_rss_bytes"],
         "cgroup_memory_peak_bytes":report["cgroup_memory_peak_bytes"]}


def validate_calibration(report,out):
 require(report.get("release_qualified") is False and report.get("model_manifest_sha256")==MODEL
         and report.get("source_sha256")==FIXTURE_SHA,"calibration provenance")
 require(report.get("frames")==1920000 and report.get("duration_ms")==120000
      and report.get("sample_rate")==16000 and report.get("chunks")==79,"calibration sample alignment")
 for name in ("process_peak_rss_bytes","cgroup_memory_peak_bytes"):
  x=report.get(name);require(type(x) is int and 0<x<=MEMORY,"calibration memory bound")
 require(report.get("cgroup_memory_limit_bytes")==MEMORY,"calibration hard memory cap missing")
 elapsed=report.get("separation_elapsed_s");load=report.get("model_load_s")
 require(type(elapsed) in (int,float)and type(load) in (int,float)and math.isfinite(elapsed+load)
       and 0<elapsed and 0<=load and elapsed+load<=300,"calibration time budget")
 digests=report.get("stream_sha256")
 require(type(digests) is list and len(digests)==2,"calibration stream count")
 for i,d in enumerate(digests):
  path=out/f"anonymous-{i}.wav";verify(path,d)
  with wave.open(str(path),"rb") as w:
   require((w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype(),w.getnframes())
           ==(1,2,16000,"NONE",1920000),"separated WAV sample alignment")
   require(len(w.readframes(w.getnframes()))==3840000,"truncated separated WAV")
 return {"stream_sha256":digests,"frames":report["frames"],"duration_ms":report["duration_ms"],
         "memory_peak_bytes":report["cgroup_memory_peak_bytes"],"elapsed_seconds":elapsed+load}


def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument("--image",required=True)
 p.add_argument("--scanner",required=True,type=Path)
 p.add_argument("--scanner-sha256",required=True)
 p.add_argument("--db-cache",required=True,type=Path)
 p.add_argument("--fixture",type=Path)
 p.add_argument("--weights",type=Path)
 p.add_argument("--scan-only",action="store_true")
 p.add_argument("--calibration-out",type=Path,help="explicit empty writable public research output directory; run only after resource probe passes")
 a=p.parse_args()
 report=scan(a.image,a.scanner,a.scanner_sha256,a.db_cache)
 audit=audit_python(a.image)
 print(json.dumps({"local_scan":report,"python_audit":audit,"release_qualified":False}),flush=True)
 if a.scan_only:return
 require(a.fixture is not None and a.fixture.name==FIXTURE and a.weights is not None,
         "explicit pinned calibration fixture and weights required")
 verify(a.fixture,FIXTURE_SHA)
 for name,d in WEIGHTS.items():verify(a.weights/name,d)
 # Mount only the selected public clip and three exact inference checkpoint files.
 args=["docker","run","--rm","--pull","never","--network","none","--read-only","--user","65532:65532","--cap-drop","ALL",
       "--security-opt","no-new-privileges","--memory","2g","--memory-swap","2g","--cpus","2","--pids-limit","128",
       "--tmpfs","/tmp:rw,nosuid,nodev,noexec,size=64m",
       "-v",f"{a.fixture.resolve()}:/speech/{FIXTURE}:ro"]
 for name in WEIGHTS:args+=["-v",f"{(a.weights/name).resolve()}:/weights/{name}:ro"]
 engine_args=[a.image,"--fixture",f"/speech/{FIXTURE}","--weights","/weights"]
 result=subprocess.run(args+engine_args+["--probe"],capture_output=True,text=True,timeout=120)
 require(result.returncode==0,f"public probe rejected (exit {result.returncode})")
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
 require(len(rows)==2,"unexpected probe response")
 summary=validate_probe(rows[0],rows[1])
 print(json.dumps({"probe":summary,
   "bounded_calibration_feasible":summary["estimated_79_window_seconds"]<=300,
   "release_qualified":False}),flush=True)
 if a.calibration_out is not None:
  require(summary["estimated_79_window_seconds"]<=300,"probe predicts calibration outside time budget")
  out=a.calibration_out.resolve()
  require(out.is_dir() and not any(out.iterdir()),"fresh empty calibration output directory required")
  begin=time.monotonic()
  result=subprocess.run(args+["-v",f"{out}:/out"]+engine_args+["--out","/out","--deadline","300"],
       capture_output=True,text=True,timeout=320)
  require(result.returncode==0,f"public calibration rejected (exit {result.returncode})")
  rows=[json.loads(line)for line in result.stdout.splitlines()if line.startswith("{")]
  require(len(rows)>=2,"unexpected calibration response")
  calibrated=validate_calibration(rows[-1],out)
  require(time.monotonic()-begin<=320,"calibration exceeded wall-time cap")
  evidence={"schema":EVIDENCE_SCHEMA,"local_scan":report,"python_audit":audit,"probe":summary,"separator":rows[-1],
            "calibration":calibrated,"release_qualified":False,"deployment_authorized":False}
  with (out/"calibration-evidence.json").open("x") as f:f.write(json.dumps(evidence,indent=2)+"\n")
  print(json.dumps({"calibration":calibrated,"release_qualified":False}),flush=True)


if __name__=="__main__":main()
