"""Paired, offline English mixed-mono recording diagnostic; never release authorization.

AMI Meeting Corpus by the AMI Consortium, CC BY 4.0,
https://groups.inf.ed.ac.uk/ami/corpus/license.shtml. Sources and annotation ZIP
are pre-fetched, hashed inputs; no network calls occur here, and only counts,
scores and typed gap timestamps leave the disposable inference containers.
"""
import argparse
import collections
import hashlib
import json
import math
from pathlib import Path
import re
import runpy
import subprocess
import time
import wave
import xml.etree.ElementTree as ET
import zipfile

HERE = Path(__file__).resolve().parent
coverage = runpy.run_path(str(HERE / "meeting-coverage.py"))
conv = runpy.run_path(str(HERE / "conversation-quality.py"))
unit = coverage["unit"]
DURATION = 120
TOL = 2.0
# Preselected from reference annotation only, before running either engine.
# The calibration meeting appeared in the earlier diagnostic. Other recordings
# have different sessions, but the scenario groups/speakers may recur.
FIXTURES = {
    "calibration": ("TS3003a", 540, "b6ce59ff735c234afdd94b13744aa26f6785af746170543fd03b33160e920a6d"),
    "high-overlap": ("IS1009b", 930, "07c2891ae6ad7c507b2a4f15b2dcd0a2343491df9e4e6a58f9db0d0b2c5e1382"),
    "no-overlap": ("TS3003b", 300, "0c94f3a09ab747caa7714efe8852f5ff37d36cf272b75709344991df1aa266ca"),
    "natural": ("ES2004b", 60, "ad0cf07c42b1694ccf7bea8f1a37348d9cfab194787abc7d050b29ba56e365c8"),
}
ASSET_DIGESTS = {
    "model/config.json": "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
    "model/model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
    "model/tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "model/vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
    "vad.onnx": "59892301a48e373121ff29ef512598b4e5ff7ebba1a461e05d490fb3c21b354b",
}
# Exact incumbent production _words() + same decode_audio routine, not a
# separate faster-whisper script with a different set of decoding defaults.
LEGACY = """import json, sys
from faster_whisper import decode_audio
from callsight.providers.whisper_asr import WhisperASR
provider = WhisperASR(model='/model', diarization='')
words = provider._words(decode_audio(sys.argv[1]))
print(json.dumps({'words':[{'start':float(a),'end':float(b),'word':w} for a,b,w in words]}))
"""


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify(path, digest):
    if not path.is_file() or sha(path) != digest:
        raise ValueError("missing or mismatched immutable fixture: " + path.name)


def reference(archive, meeting, start, duration=DURATION):
    end = start + duration
    refs, segments = [], []
    with zipfile.ZipFile(archive) as z:
        for sp in "ABCD":
            for x in ET.fromstring(z.read(f"segments/{meeting}.{sp}.segments.xml")):
                a, b = float(x.attrib["transcriber_start"]), float(x.attrib["transcriber_end"])
                if a < end and b > start and b > a:
                    segments.append((max(a, start), min(b, end), sp))
            for x in ET.fromstring(z.read(f"words/{meeting}.{sp}.words.xml")):
                if x.tag != "w" or "punc" in x.attrib or not {"starttime", "endtime"} <= x.attrib.keys():
                    continue
                a,b = float(x.attrib["starttime"]), float(x.attrib["endtime"])
                if start <= a < b <= end:
                    refs.extend(((a+b)/2, sp, t) for t in unit(x.text or ""))
    if not refs:
        raise ValueError("empty reference")
    return sorted((t-start, w, any(a <= t < b and sp != other for a,b,other in segments))
                  for t,sp,w in refs)


def clip_file(root, meeting, offset, digest, duration=DURATION):
    src = root / f"{meeting}-source.wav"
    verify(src, digest)
    clip = root / f"{meeting}-{offset}-{duration}.wav"
    with wave.open(str(src)) as r, wave.open(str(clip), "wb") as w:
        if (r.getnchannels(), r.getsampwidth(), r.getframerate()) != (1, 2, 16000):
            raise ValueError("source not mono 16k signed PCM")
        if r.getnframes() < (offset + duration) * 16000:
            raise ValueError("source too short")
        r.setpos(offset * 16000)
        w.setparams(r.getparams())
        w.writeframes(r.readframes(duration * 16000))
    return clip


def time_constrained_edits(refs, pred, tolerance=TOL):
    """Classic DP chronological edit cost; matches/substitutions must be time-close.

    This is speaker-agnostic but order sensitive during simultaneous speech,
    unlike ORC-WER. It cannot mistake a word several seconds away for a match.
    """
    pred=sorted(pred)
    previous = list(range(len(pred)+1))
    for i,(t,w,_) in enumerate(sorted(refs),1):
        current = [i]
        for j,(s,v) in enumerate(pred,1):
            cost = previous[j-1] + (w != v) if abs(t-s) <= tolerance else math.inf
            current.append(min(current[-1]+1, previous[j]+1, cost))
        previous = current
    return previous[-1]


def match_indices(refs, pred):
    """Map each normalized ref index to one time-close same-token observation."""
    rr, pp = collections.defaultdict(list), collections.defaultdict(list)
    for idx,(t,w,_) in enumerate(sorted(refs)):
        rr[w].append((t,idx))
    for t,w in sorted(pred):
        pp[w].append(t)
    matched={}
    for token, times in rr.items():
        candidates=pp[token]
        i=j=0
        while i<len(times) and j<len(candidates):
            t,idx=times[i];delta=candidates[j]-t
            if delta < -TOL:
                j+=1
            elif delta > TOL:
                i+=1
            else:
                matched[idx]=abs(delta);i+=1;j+=1
    return matched


def timing_stats(refs, pred):
    """One-to-one same-token match with fixed 2s bound, as coverage score."""
    errors=sorted(match_indices(refs,pred).values())
    return {"matched_words": len(errors), "uncovered_reference_words": len(refs)-len(errors),
            "matched_timestamp_abs_p50_s": round(errors[(len(errors)-1)//2],3) if errors else None,
            "matched_timestamp_abs_p95_s": round(errors[math.ceil(.95*len(errors))-1],3) if errors else None}


def paired_matches(refs, incumbent, candidate, native_plan=()):
    """Counts only; raw words never leave this diagnostic. Optional native plan
    contains exact numeric sample spans (start,end,owned-start,owned-end).
    """
    left,right=set(match_indices(refs,incumbent)),set(match_indices(refs,candidate))
    groups={"overlap":collections.Counter(),"nonoverlap":collections.Counter()}
    locations={"outside_native_spans":collections.Counter(),"near_native_boundary":collections.Counter(),
               "inside_native_spans":collections.Counter()}
    for i,(t,_,overlap) in enumerate(sorted(refs)):
        label="both" if i in left and i in right else "incumbent_only" if i in left else "candidate_only" if i in right else "neither"
        groups["overlap" if overlap else "nonoverlap"][label]+=1
        if native_plan:
            sample=t*16000
            covered=any(a<=sample<b for a,b,_,_ in native_plan)
            near_boundary=any(abs(sample-boundary)<=8000 for a,b,lo,hi in native_plan for boundary in (lo,hi))
            locations["outside_native_spans" if not covered else "near_native_boundary" if near_boundary else "inside_native_spans"][label]+=1
    result={"reference_match_partitions":{k:dict(v) for k,v in groups.items()}}
    if native_plan:result["reference_match_by_native_plan"]={k:dict(v) for k,v in locations.items()}
    return result


def score(refs, pred):
    report=coverage["score"](refs,pred)
    report.update(time_constrained_chronological_wer=time_constrained_edits(refs,pred)/len(refs))
    report.update(timing_stats(refs,pred))
    return report


def identity(image):
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("exact image ID required, not tag")
    out=subprocess.run(["docker","image","inspect",image,"--format","{{.Id}} {{.Architecture}}"],
                       check=True,capture_output=True,text=True,timeout=20).stdout.strip()
    if out != image+" arm64":
        raise ValueError("image identity/architecture mismatch")
    return image


def infer(args, role, path):
    image=args.legacy_image if role=="incumbent" else args.native_image
    command=["docker","run","--rm","--pull","never","--network","none","--read-only",
             "--cap-drop","ALL","--security-opt","no-new-privileges","--memory","2g","--cpus","2",
             "--pids-limit","128","--tmpfs","/tmp:rw,nosuid,nodev,noexec,size=32m",
             "-v",f"{path.parent}:/speech:ro","-v",f"{args.assets/'model'}:/model:ro"]
    if role=="incumbent":
        command+=["-e","HF_HUB_OFFLINE=1","-e","TRANSFORMERS_OFFLINE=1",
                  "-e","OMP_NUM_THREADS=2","-e","OPENBLAS_NUM_THREADS=2",
                  "--entrypoint","python",image,"-B","-c",LEGACY,f"/speech/{path.name}"]
    else:
        command+=["--tmpfs","/spool:rw,nosuid,nodev,noexec,size=512m,mode=0700,uid=65532,gid=65532",
                   "-v",f"{args.assets/'vad.onnx'}:/vad.onnx:ro",image,
                   "/usr/local/bin/native-asr","--source-full",f"/speech/{path.name}","/model",
                   "/vad.onnx","multilingual-small","en","/spool"]
    p=subprocess.run(command,capture_output=True,text=True,timeout=300)
    if p.returncode:
        # Reuse finite numeric native failure contract, never print raw stdout/stderr.
        failures=[s for s in p.stderr.splitlines() if re.fullmatch(r"native ASR failed: [A-Za-z][A-Za-z0-9 _:.()/-]{0,60}",s)]
        raise RuntimeError(failures[-1] if failures else f"engine exit {p.returncode}")
    result=json.loads(p.stdout)
    if role=="candidate":
        if result.get("version") not in (1,3) or result.get("stereo") is not False or abs(result["duration_seconds"]-DURATION)>.01:
            raise ValueError("invalid native response shape")
        coverage["wire"]["validate_result"](result,max_duration=DURATION,allow_partial=True)
    words=result["words"]
    if not words or len(words)>100000 or not all(
        isinstance(x["word"],str) and math.isfinite(x["start"]) and math.isfinite(x["end"])
        and 0<=x["start"]<=x["end"]<=DURATION+.002 for x in words):
        raise ValueError("invalid or empty timed prediction")
    if not all(a["start"]<=b["start"]+.002 for a,b in zip(words,words[1:])):
        raise ValueError("timestamp order")
    pred=[(min(DURATION,(x["start"]+x["end"])/2),t) for x in words for t in unit(x["word"])]
    if not pred:
        raise ValueError("empty normalized hypothesis")
    return pred, result.get("unclear_audio",[]), all(a["end"]<=b["start"]+.002 for a,b in zip(words,words[1:]))


def checked_plan(value):
    if type(value) is not dict or type(value.get("plan")) is not list or not 0 < len(value["plan"]) <= 256:
        raise ValueError("invalid numeric plan")
    plan=value["plan"]
    for c in plan:
        if (type(c) is not list or len(c)!=4 or not all(type(x) is int for x in c)
                or not 0 <= c[0] <= c[2] < c[3] <= c[1] <= DURATION*16000):
            raise ValueError("invalid numeric plan span")
    if not all(a[2] < b[2] and a[3] <= b[2] for a,b in zip(plan,plan[1:])):
        raise ValueError("invalid numeric plan ownership")
    return plan


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("legacy-image","native-image"): p.add_argument("--"+n,required=True)
    for n in ("fixtures","assets"): p.add_argument("--"+n,required=True,type=lambda s:Path(s).resolve())
    p.add_argument("--condition",choices=FIXTURES)
    p.add_argument("--role",choices=("incumbent","candidate"))
    p.add_argument("--calibration-plan-json",type=Path,help="optional numeric VAD trace for the exact calibration fixture")
    args=p.parse_args()
    native_plan=[]
    if args.calibration_plan_json:
        if args.condition!="calibration" or args.role or args.calibration_plan_json.stat().st_size>65536:
            p.error("numeric plan is only for paired calibration")
        native_plan=checked_plan(json.loads(args.calibration_plan_json.read_text()))
    for name,digest in ASSET_DIGESTS.items():verify(args.assets/name,digest)
    print(json.dumps({"incumbent":identity(args.legacy_image),"candidate":identity(args.native_image),
                      "model_sha256":ASSET_DIGESTS["model/model.bin"],"release_qualified":False}),flush=True)
    annotation=args.fixtures/"ami-annotations.zip";verify(annotation,conv["AMI"]["annotation_sha"])
    all_ok=True
    for condition,(meeting,start,digest) in FIXTURES.items():
        if args.condition and condition!=args.condition:continue
        clip=clip_file(args.fixtures,meeting,start,digest);refs=reference(annotation,meeting,start)
        pair={}
        for role in ("incumbent","candidate"):
            if args.role and role!=args.role:continue
            begin=time.monotonic();reject=None
            try:
                pred,gaps,nonoverlap=infer(args,role,clip)
            except Exception as e:
                pred=[];gaps=[];nonoverlap=False;reject=conv["reject_reason"](e);all_ok=False
            pair[role]=pred
            report=score(refs,pred)
            report.update(role=role,condition=condition,meeting=meeting,start_s=start,duration_s=DURATION,
                          clip_sha256=sha(clip),reject=reject,
                          transcription_status="failed" if reject else "partial" if gaps else "complete",
                          unclear_audio=gaps,unclear_audio_seconds=round(sum(g["end"]-g["start"] for g in gaps),3),
                          nonoverlapping_timestamp_order=nonoverlap,elapsed_seconds=round(time.monotonic()-begin,2))
            print(json.dumps(report),flush=True)
        if len(pair)==2:
            print(json.dumps({"meeting":meeting,"condition":condition,**paired_matches(refs,pair["incumbent"],pair["candidate"],native_plan)}),flush=True)
    print(json.dumps({"all_requested_transcripts_valid":all_ok,"release_qualified":False}),flush=True)
    return 0 if all_ok else 1 # diagnostic report, never a release receipt


if __name__=="__main__":raise SystemExit(main())
