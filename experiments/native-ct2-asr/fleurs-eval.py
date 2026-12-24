"""Offline native evaluation on deterministic, attributed public FLEURS speech.

Three initial test clips each for Hindi, French and Japanese. Metric: WER for
space-delimited languages and CER for Japanese. Not a representative call
benchmark. Rejections count as failures, never silently excluded.
"""
from pathlib import Path
import argparse
import hashlib
import json
import math
import subprocess
import tempfile
import unicodedata
import wave


def units(text, code):
    normalized = unicodedata.normalize("NFC", text.casefold())
    if code == "ja":
        return [c for c in normalized if unicodedata.category(c)[0] in "LMN"]
    return "".join(c if unicodedata.category(c)[0] in "LMN" or c.isspace() else " " for c in normalized).split()


def edit(a, b):
    row = list(range(len(b)+1))
    for x in a:
        nxt = [row[0]+1]
        for j,y in enumerate(b,1):
            nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]


def verify(path, digest):
    assert path.is_file() and path.stat().st_size < 2*1024*1024
    assert hashlib.sha256(path.read_bytes()).hexdigest()==digest, path.name


def native(args, fixture, language):
    proc = subprocess.run(["docker","run","--rm","--network","none","--read-only","--cap-drop","ALL",
        "--security-opt","no-new-privileges","--memory","2g","--cpus","2","--pids-limit","128",
        "--tmpfs","/tmp:rw,nosuid,nodev,noexec,size=128m",
        "-v",f"{args.assets}:/speech:ro","-v",f"{args.model}:/model:ro",
        "-v",f"{args.vad}:/vad.onnx:ro",args.image,"/usr/local/bin/native-asr","--source",
        f"/speech/{fixture}", "/model","/vad.onnx","multilingual-small",language],
        text=True,capture_output=True,timeout=180)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip()[:400])
    out=json.loads(proc.stdout)
    assert out["version"]==1 and out["words"], fixture
    assert not out["stereo"], fixture
    with wave.open(str(args.assets/fixture)) as w:
        duration=w.getnframes()/w.getframerate()
    assert abs(out["duration_seconds"]-duration)<.01
    assert all(math.isfinite(w["start"]) and math.isfinite(w["end"]) and 
               0<=w["start"]<=w["end"]<=duration for w in out["words"])
    assert all(a["end"]<=b["start"]+.002 for a,b in zip(out["words"],out["words"][1:]))
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--image",required=True)
    for n in ("assets","model","vad"):
        p.add_argument("--"+n,type=lambda x:Path(x).resolve(),required=True)
    p.add_argument("--report-only",action="store_true",help="Report research metrics without treating quality as release clearance")
    args=p.parse_args()
    manifest=json.loads(Path(__file__).with_name("fleurs-fixtures.json").read_text())
    stats={}
    for f in manifest["files"]:
        verify(args.assets/f["file"], f["sha256"])
    for mode in ("forced","auto"):
        for f in manifest["files"]:
            lang=f["language"]
            totals=stats.setdefault((mode,lang),[0,0,0])
            ref=units(f["reference"],lang)
            totals[1]+=len(ref)
            try:
                out=native(args,f["file"],lang if mode=="forced" else "auto")
                pred="".join(w["word"] for w in out["words"])
                errors=edit(ref,units(pred,lang)); totals[0]+=errors
                print(json.dumps({"clip":f["file"],"mode":mode,"errors":errors,"units":len(ref),
                                  "metric":"CER" if lang=="ja" else "WER"},ensure_ascii=False),flush=True)
            except Exception as exc:
                totals[2]+=1;totals[0]+=len(ref)
                print(json.dumps({"clip":f["file"],"mode":mode,"rejected":str(exc)},ensure_ascii=False),flush=True)
    print(json.dumps({f"{m}/{l}":{"errors":e,"units":n,"rejected":r,"error_rate":e/n} for (m,l),(e,n,r) in stats.items()},indent=2))
    # Do not silently ignore rejected utterances; a quality report is not a
    # release parity gate. CI must exercise the actual language implementation.
    if not args.report_only:
        assert all(r==0 for _,_,r in stats.values()), "individual multilingual clip rejected"


if __name__=="__main__":
    main()
