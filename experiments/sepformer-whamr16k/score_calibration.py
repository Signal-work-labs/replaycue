#!/usr/bin/env python3
"""Score the one public calibration fixture after a guarded separation run.

Never accepts real user recordings or claims release/speaker attribution.
Per-stream native ASR uses the exact #93 image with the existing security,
confidence, timestamp and partial guards. Both channels are scored raw and
under the conservative exact-acoustic duplicate policy; no unsafe dedup.
"""
import argparse
import collections
from datetime import datetime,timezone,timedelta
import json
import math
from pathlib import Path
import re
import runpy
import subprocess
import time

HERE=Path(__file__).resolve().parent
NATIVE=HERE.parent/"native-ct2-asr"
guard=runpy.run_path(str(HERE/"guarded_probe.py"))
paired=runpy.run_path(str(NATIVE/"paired-meeting-quality.py"))
anonymous=runpy.run_path(str(NATIVE/"anonymous_streams.py"))
IMAGE="sha256:d815e8401c8fd8496ebb6abb7fdbbfd0f5474d50b820939085a2b036272be641"
DURATION=120
MEMORY=2*1024**3
SOURCE=guard["FIXTURE_SHA"]
MODEL=guard["MODEL"]

def require(c,m):
 if not c:raise ValueError(m)

def invoke_native(path,assets):
 args=["docker","run","--rm","--pull","never","--network","none","--read-only","--user","65532:65532",
       "--cap-drop","ALL","--security-opt","no-new-privileges","--memory","2g","--memory-swap","2g","--cpus","2",
       "--pids-limit","128","--tmpfs","/tmp:rw,nosuid,nodev,noexec,size=32m",
       "--tmpfs","/spool:rw,nosuid,nodev,noexec,size=512m,mode=0700,uid=65532,gid=65532",
       "-v",f"{path.resolve()}:/speech/stream.wav:ro",
       "-v",f"{assets.resolve()/'model'}:/model:ro",
       "-v",f"{assets.resolve()/'vad.onnx'}:/vad.onnx:ro","--entrypoint","sh",IMAGE,
       "-c","/usr/local/bin/native-asr --source-full /speech/stream.wav /model /vad.onnx multilingual-small en /spool; rc=$?; if [ -r /sys/fs/cgroup/memory.peak ]; then printf 'RC_MEMORY_PEAK=%s\\n' \"$(cat /sys/fs/cgroup/memory.peak)\" >&2; fi; exit \"$rc\""]
 start=time.monotonic()
 try:r=subprocess.run(args,capture_output=True,text=True,timeout=300)
 except subprocess.TimeoutExpired:return [],{"status":"reject","reason":"native timeout","elapsed_seconds":300.,"peak_memory_bytes":None,"unclear_seconds":None}
 elapsed=round(time.monotonic()-start,3)
 peak=next((int(m[1])for line in r.stderr.splitlines() if (m:=re.fullmatch(r"RC_MEMORY_PEAK=([0-9]+)",line))),None)
 info={"status":"reject","elapsed_seconds":elapsed,"peak_memory_bytes":peak,"unclear_seconds":None}
 if r.returncode:
  reason=next((m[1]for s in r.stderr.splitlines()if (m:=re.fullmatch(r"native ASR failed: ([A-Za-z][A-Za-z0-9 _:.()/-]{0,60})",s))),"native rejected")
  info["reason"]=reason
  return [],info
 require(len(r.stdout.encode())<=16*1024**2,"oversized native result")
 result=json.loads(r.stdout)
 if result.get("error")=="no_speech":
  info["status"]="no_speech";return [],info
 require(result.get("stereo") is False and abs(result["duration_seconds"]-DURATION)<=.01,
         "invalid native timed response")
 paired["coverage"]["wire"]["validate_result"](result,max_duration=DURATION,allow_partial=True)
 words=[{"start_ms":round(w["start"]*1000),"end_ms":round(w["end"]*1000),"word":w["word"]}
        for w in result["words"]]
 gaps=result.get("unclear_audio",[])
 info.update(status="partial" if gaps else "complete",unclear_seconds=round(sum(g["end"]-g["start"]for g in gaps),3))
 return words,info

def tokens(words):
 return [((w["start_ms"]+w["end_ms"])/2000.,t) for w in words for t in paired["unit"](w["word"])]

def potential_duplicates(a,b,tolerance=.25):
 """Diagnostic count only; identical concurrent words may be legitimate."""
 x,y=collections.defaultdict(list),collections.defaultdict(list)
 for t,w in sorted(a):x[w].append(t)
 for t,w in sorted(b):y[w].append(t)
 n=0
 for w,aa in x.items():
  bb=y[w];i=j=0
  while i<len(aa) and j<len(bb):
   delta=aa[i]-bb[j]
   if abs(delta)<=tolerance:n+=1;i+=1;j+=1
   elif delta<0:i+=1
   else:j+=1
 return n

def calibration_screen(metrics,stream_info,separation_time):
 require(metrics["reference_words"]==166 and metrics["overlap_reference_words"]==54,"unexpected calibration reference")
 overlap=round(metrics["overlap_word_recall"]*54)
 nonoverlap=round(metrics["nonoverlap_word_recall"]*112)
 quality=(overlap>=42 and nonoverlap>=82 and metrics["chronological_wer"]<=48/166
          and all(s["status"]=="complete" and s["unclear_seconds"]==0 for s in stream_info))
 total=separation_time+sum(s["elapsed_seconds"]for s in stream_info)
 resource=total<=300 and all(type(s["peak_memory_bytes"]) is int and 0<s["peak_memory_bytes"]<=MEMORY for s in stream_info)
 return {"quality_screen_passed":quality,"resource_screen_passed":resource,
         "ready_to_freeze_for_independent_holdout":quality and resource,
         "total_separation_and_asr_seconds":round(total,3),"release_qualified":False}

def verify_calibration_receipt(evidence,calibration_dir,scanner,scanner_sha,db):
 require(type(evidence) is dict and evidence.get("schema")==guard["EVIDENCE_SCHEMA"]
         and evidence.get("release_qualified") is False and evidence.get("deployment_authorized") is False,
         "not exact-image calibration evidence")
 prior=evidence["local_scan"];built=datetime.fromisoformat(prior["db_built"].replace("Z","+00:00"))
 counts=prior["severity_counts"]
 require(type(counts) is dict and all(k in ("Negligible","Low","Unknown","Medium","High","Critical") and type(v) is int and v>=0 for k,v in counts.items())
      and timedelta(minutes=-5)<=datetime.now(timezone.utc)-built<=timedelta(hours=24)
      and not any(counts.get(s,0) for s in ("Medium","High","Critical")),"separator scan absent, failed or stale")
 image=prior["image"]
 require(type(image) is str and guard["IMAGE"].fullmatch(image) and image!=IMAGE,
         "exact separator image identity required")
 expected={"public_packages_audited":len(json.loads((HERE/"versions.json").read_text())),"advisory_matches":0,
           "source_manifest_sha256":guard["source_manifest"]()}
 require(evidence["python_audit"]==expected,"separator closure or source manifest mismatch")
 verified=guard["validate_calibration"](evidence["separator"],calibration_dir)
 require(evidence["calibration"]==verified,"calibration digest/resource receipt mismatch")
 # Never trust the recorded zero-findings receipt alone. Repeat exact-image
 # scan and installed code/closure audit before any separated-stream ASR.
 current=guard["scan"](image,scanner,scanner_sha,db)
 require(current["image"]==image,"rechecked separator image mismatch")
 require(guard["audit_python"](image)==expected,"rechecked separator closure/source mismatch")
 return verified,current


def main():
 p=argparse.ArgumentParser(description=__doc__)
 for n in ("scanner","db-cache","fixture","assets","annotations","calibration-out"):
  p.add_argument("--"+n,type=Path,required=True)
 p.add_argument("--scanner-sha256",required=True)
 a=p.parse_args()
 # Fresh native image scan; never evaluate with stale or failed release-runtime scan.
 report=guard["scan"](IMAGE,a.scanner,a.scanner_sha256,a.db_cache)
 guard["verify"](a.fixture,SOURCE)
 calibration_dir=a.calibration_out.resolve()
 file=calibration_dir/"calibration-evidence.json"
 require(file.stat().st_size<=65536,"oversized separation evidence")
 evidence=json.loads(file.read_text())
 verified,separator_scan=verify_calibration_receipt(evidence,calibration_dir,a.scanner,a.scanner_sha256,a.db_cache)
 for name,h in paired["ASSET_DIGESTS"].items():paired["verify"](a.assets/name,h)
 paired["verify"](a.annotations,paired["conv"]["AMI"]["annotation_sha"])
 refs=paired["reference"](a.annotations,"TS3003a",540)
 paths=[calibration_dir/f"anonymous-{i}.wav" for i in range(2)]
 observations=[];infos=[]
 for path in paths:
  words,info=invoke_native(path,a.assets);observations.append(words);infos.append(info)
 if not any(observations):
  raw=[];dedup=[];suppressed=0;ambiguous=0
 else:
  bundle={"schema":anonymous["SCHEMA"],"source_sha256":SOURCE,"separator_sha256":MODEL,
          "asr_image_sha256":IMAGE.split(":")[1],"duration_ms":120000,
          "streams":[{"sha256":h,"words":w} for h,w in zip(verified["stream_sha256"],observations)]}
  checked=anonymous["validate_bundle"](bundle,a.fixture,paths,expected_source_sha256=SOURCE,
         expected_separator_sha256=MODEL,expected_asr_image_sha256=IMAGE.split(":")[1])
  raw=tokens(checked["raw_words"]);dedup=tokens(checked["exact_acoustic_deduplicated_words"])
  suppressed=checked["exact_acoustic_duplicates_suppressed"];ambiguous=checked["ambiguous_same_time_same_word_preserved"]
 raw_score=paired["score"](refs,raw);dedup_score=paired["score"](refs,dedup)
 screen=calibration_screen(dedup_score,infos,verified["elapsed_seconds"])
 print(json.dumps({"native_scan":report,"separator_rescan":separator_scan,"source_sha256":SOURCE,"separator_manifest_sha256":MODEL,
      "raw_score":raw_score,"exact_acoustic_dedup_score":dedup_score,"exact_duplicates_suppressed":suppressed,
      "ambiguous_same_time_same_word_preserved":ambiguous,
      "near_time_same_token_potential_duplicates":potential_duplicates(*[tokens(w)for w in observations]),
      "stream_results":infos,**screen,"deployment_authorized":False},indent=2))

if __name__=="__main__":main()
